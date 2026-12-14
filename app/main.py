from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from app.middleware.forbidden import ForbiddenMiddleware
from app.middleware.rate_limit import RateLimitMiddleware
from app.routers import auth, boards, operators, statuses_sprints, tasks

app = FastAPI(
    title="Task Board API",
    version="1.0.0",
    description="REST API системы «Доска задач»",
)

# Порядок добавления middleware в Starlette/FastAPI обратный:
# сначала выполнится RateLimitMiddleware, затем ForbiddenMiddleware.
app.add_middleware(ForbiddenMiddleware)
app.add_middleware(RateLimitMiddleware)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    details = []
    for err in exc.errors():
        loc = err.get("loc", [])
        field = str(loc[-1]) if loc else "body"
        details.append({"field": field, "message": err.get("msg", "Некорректное значение")})
    return JSONResponse(
        status_code=400,
        content={
            "error": {
                "code": "VALIDATION_ERROR",
                "message": "Переданные данные не прошли проверку",
                "details": details,
            }
        },
    )


app.include_router(auth.router)
app.include_router(boards.router)
app.include_router(statuses_sprints.router)
app.include_router(tasks.router)
app.include_router(operators.router)