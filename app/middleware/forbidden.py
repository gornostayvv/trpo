import uuid
from typing import Any, Dict, List, Optional, Set, Tuple

import psycopg
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.db import get_db_connection

# Карта защищённых путей: (HTTP-метод, префикс пути) -> допустимые роли
PROTECTED_RULES: Dict[Tuple[str, str], Set[str]] = {
    ("POST", "/api/v1/boards"): {"ADMIN"},
    ("PATCH", "/api/v1/boards/"): {"ADMIN"},
    ("DELETE", "/api/v1/boards/"): {"ADMIN"},
    ("POST", "/api/v1/operators"): {"ADMIN"},
    ("POST", "/api/v1/statuses"): {"OPERATOR", "ADMIN"},
    ("PATCH", "/api/v1/statuses/"): {"OPERATOR", "ADMIN"},
    ("DELETE", "/api/v1/statuses/"): {"OPERATOR", "ADMIN"},
    ("POST", "/api/v1/sprints"): {"OPERATOR", "ADMIN"},
    ("DELETE", "/api/v1/sprints/"): {"OPERATOR", "ADMIN"},
    ("POST", "/api/v1/tasks"): {"OPERATOR", "ADMIN"},
    ("DELETE", "/api/v1/tasks/"): {"OPERATOR", "ADMIN"},
}


def _error_response(
    status_code: int,
    code: str,
    message: str,
    details: Optional[List[Dict[str, str]]] = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": code,
                "message": message,
                "details": details if details is not None else [],
            }
        },
    )


def _match_allowed_roles(method: str, path: str) -> Optional[Set[str]]:
    exact_key = (method, path)
    if exact_key in PROTECTED_RULES:
        return PROTECTED_RULES[exact_key]

    if method == "POST" and path.startswith("/api/v1/boards/") and path.endswith("/statuses"):
        return {"OPERATOR", "ADMIN"}
    if method == "POST" and path.startswith("/api/v1/boards/") and path.endswith("/sprints"):
        return {"OPERATOR", "ADMIN"}

    # Смена статуса задачи доступна любому авторизованному пользователю
    if method == "PATCH" and path.startswith("/api/v1/tasks/") and path.endswith("/status"):
        return None

    # Остальные PATCH по задачам (редактирование, назначение исполнителя, назначение спринта)
    if method == "PATCH" and path.startswith("/api/v1/tasks/"):
        return {"OPERATOR", "ADMIN"}

    for (rule_method, rule_prefix), roles in PROTECTED_RULES.items():
        if rule_prefix.endswith("/") and method == rule_method and path.startswith(rule_prefix):
            return roles

    return None


def _load_account(user_id_raw: Optional[str]) -> Optional[Dict[str, Any]]:
    if not user_id_raw:
        return None
    try:
        user_uuid = uuid.UUID(user_id_raw.strip())
    except ValueError:
        return None

    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT account_id, email, full_name, role,
                           email_confirmed, is_logged_in, is_blocked
                    FROM accounts
                    WHERE account_id = %s
                    """,
                    (str(user_uuid),),
                )
                row = cur.fetchone()
                return dict(row) if row is not None else None
    except psycopg.Error:
        return None


class ForbiddenMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        method = request.method.upper()

        user_id_raw = request.headers.get("X-User-Id")
        account = _load_account(user_id_raw)

        if account is not None and bool(account.get("is_logged_in")):
            if bool(account.get("is_blocked")):
                return _error_response(
                    403,
                    "ACCOUNT_BLOCKED",
                    "Учётная запись заблокирована администратором",
                )
            if path in {
                "/api/v1/auth/register",
                "/api/v1/auth/login",
                "/api/v1/auth/confirm-email",
                "/api/v1/auth/password-reset",
            }:
                return _error_response(
                    403,
                    "ALREADY_AUTHENTICATED",
                    "Действие недоступно для уже вошедшей учётной записи",
                )
            if not bool(account.get("email_confirmed")) and path not in {
                "/api/v1/auth/confirm-email",
                "/api/v1/auth/logout",
            }:
                return _error_response(
                    403,
                    "EMAIL_NOT_CONFIRMED",
                    "Email учётной записи не подтверждён",
                )

        allowed_roles = _match_allowed_roles(method, path)
        if allowed_roles is not None:
            if not user_id_raw or account is None or not bool(account.get("is_logged_in")):
                return _error_response(
                    401,
                    "UNAUTHORIZED",
                    "Требуется авторизация (заголовок X-User-Id)",
                )
            role = str(account.get("role", ""))
            if role not in allowed_roles:
                return _error_response(
                    403,
                    "FORBIDDEN",
                    "Недостаточно прав для выполнения операции",
                )

        request.state.current_account = account
        return await call_next(request)