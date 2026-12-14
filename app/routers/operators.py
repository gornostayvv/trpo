import hashlib
import re
import uuid
from typing import Any, Dict, Optional

import psycopg
from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.db import get_db_connection

router = APIRouter(prefix="/api/v1/operators", tags=["Operators"])

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class OperatorCreateRequest(BaseModel):
    email: str = Field(..., min_length=1, max_length=320)
    password: str = Field(..., min_length=8, max_length=128)
    fullName: Optional[str] = Field(default=None, max_length=200)


def _err(
    status_code: int,
    code: str,
    message: str,
    field: Optional[str] = None,
) -> JSONResponse:
    details = [{"field": field, "message": message}] if field is not None else []
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "details": details}},
    )


def _hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def _parse_uuid(raw_id: Optional[str]) -> Optional[uuid.UUID]:
    if not raw_id:
        return None
    try:
        return uuid.UUID(raw_id.strip())
    except ValueError:
        return None


def _validate_email(raw_email: str) -> Optional[str]:
    normalized = raw_email.strip().lower()
    if not normalized or len(normalized) > 320 or not EMAIL_REGEX.match(normalized):
        return None
    return normalized


def _validate_password_strength(password: str) -> bool:
    if not (8 <= len(password) <= 128):
        return False
    has_letter = any(ch.isalpha() for ch in password)
    has_digit = any(ch.isdigit() for ch in password)
    return has_letter and has_digit


def _require_auth(cur: Any, x_user_id: Optional[str]) -> Optional[Dict[str, Any]]:
    user_uuid = _parse_uuid(x_user_id)
    if user_uuid is None:
        return None
    cur.execute(
        """
        SELECT account_id, role, is_logged_in, is_blocked
        FROM accounts
        WHERE account_id = %s
        """,
        (str(user_uuid),),
    )
    raw = cur.fetchone()
    if raw is None:
        return None
    acc = dict(raw)
    if not bool(acc.get("is_logged_in")) or bool(acc.get("is_blocked")):
        return None
    return acc


@router.get("")
def list_operators(
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            actor = _require_auth(cur, x_user_id)
            if actor is None:
                return _err(401, "UNAUTHORIZED", "Требуется авторизация")

            cur.execute(
                """
                SELECT account_id, email
                FROM accounts
                WHERE role = 'OPERATOR'
                ORDER BY created_at ASC
                """
            )
            rows = [dict(r) for r in cur.fetchall()]

    return JSONResponse(
        status_code=200,
        content={
            "data": [
                {"id": str(row["account_id"]), "email": str(row["email"])}
                for row in rows
            ]
        },
    )


@router.post("", status_code=201)
def create_operator(
    payload: OperatorCreateRequest,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    clean_email = _validate_email(payload.email)
    if clean_email is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат email", "email")

    if not _validate_password_strength(payload.password):
        return _err(
            400,
            "VALIDATION_ERROR",
            "Пароль должен быть от 8 до 128 символов и содержать минимум одну букву и одну цифру",
            "password",
        )

    clean_name = (payload.fullName or "").strip()
    if not clean_name:
        clean_name = clean_email.split("@", 1)[0]
    if len(clean_name) > 200:
        return _err(400, "VALIDATION_ERROR", "ФИО должно быть от 1 до 200 символов", "fullName")

    pwd_hash = _hash_password(payload.password)

    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                actor = _require_auth(cur, x_user_id)
                if actor is None:
                    return _err(401, "UNAUTHORIZED", "Требуется авторизация")
                if str(actor.get("role")) != "ADMIN":
                    return _err(403, "FORBIDDEN", "Действие недоступно текущей роли")

                cur.execute(
                    "SELECT 1 FROM accounts WHERE LOWER(email) = %s",
                    (clean_email,),
                )
                if cur.fetchone() is not None:
                    return _err(
                        409,
                        "EMAIL_ALREADY_EXISTS",
                        "Email уже занят",
                        "email",
                    )

                cur.execute(
                    """
                    INSERT INTO accounts (
                        email, password_hash, full_name, role,
                        email_confirmed, is_logged_in, is_blocked
                    )
                    VALUES (%s, %s, %s, 'OPERATOR', TRUE, FALSE, FALSE)
                    RETURNING account_id, email, role
                    """,
                    (clean_email, pwd_hash, clean_name),
                )
                raw_row = cur.fetchone()
    except psycopg.Error:
        return _err(500, "DATABASE_ERROR", "Ошибка при создании оператора")

    if raw_row is None:
        return _err(500, "DATABASE_ERROR", "Не удалось создать оператора")

    row = dict(raw_row)
    return JSONResponse(
        status_code=201,
        content={
            "data": {
                "id": str(row["account_id"]),
                "email": str(row["email"]),
                "role": str(row["role"]),
            }
        },
    )