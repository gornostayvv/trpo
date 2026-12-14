import time
from collections import defaultdict, deque
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from app.config import RATE_LIMIT_MAX_REQUESTS, RATE_LIMIT_WINDOW_SECONDS


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app):
        super().__init__(app)
        self._requests: dict[str, deque[float]] = defaultdict(deque)

    async def dispatch(self, request: Request, call_next):
        client_ip = request.client.host if request.client else "unknown"
        user_header = request.headers.get("X-User-Id")
        key = user_header.strip() if user_header else f"ip:{client_ip}"

        now = time.monotonic()
        window = self._requests[key]

        while window and now - window[0] >= RATE_LIMIT_WINDOW_SECONDS:
            window.popleft()

        if len(window) >= RATE_LIMIT_MAX_REQUESTS:
            return JSONResponse(
                status_code=429,
                content={
                    "error": {
                        "code": "TOO_MANY_REQUESTS",
                        "message": "Превышен лимит запросов",
                        "details": [
                            {
                                "field": "X-User-Id",
                                "message": f"Максимум {RATE_LIMIT_MAX_REQUESTS} запросов за {RATE_LIMIT_WINDOW_SECONDS} сек.",
                            }
                        ],
                    }
                },
            )

        window.append(now)
        return await call_next(request)