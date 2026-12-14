import hashlib
import re
import uuid
from typing import Any, Dict, Optional

import psycopg
from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.db import get_db_connection

router = APIRouter(prefix="/api/v1", tags=["Auth & Accounts"])

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=1, max_length=320)
    password: str = Field(..., min_length=8, max_length=128)
    fullName: str = Field(..., min_length=1, max_length=200)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=1, max_length=320)
    password: str = Field(..., min_length=1, max_length=128)


class ConfirmEmailRequest(BaseModel):
    email: str = Field(..., min_length=1, max_length=320)


class PasswordResetRequest(BaseModel):
    email: str = Field(..., min_length=1, max_length=320)
    newPassword: str = Field(..., min_length=8, max_length=128)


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


def _check_already_authenticated(cur: Any, x_user_id: Optional[str]) -> Optional[JSONResponse]:
    user_uuid = _parse_uuid(x_user_id)
    if user_uuid is None:
        return None
    cur.execute(
        "SELECT is_logged_in FROM accounts WHERE account_id = %s",
        (str(user_uuid),),
    )
    row = cur.fetchone()
    if row is not None and bool(dict(row).get("is_logged_in")):
        return _err(403, "ALREADY_AUTHENTICATED", "Выполнен вход в другую учётную запись")
    return None


def _get_logged_in_account(cur: Any, x_user_id: Optional[str]) -> Optional[Dict[str, Any]]:
    user_uuid = _parse_uuid(x_user_id)
    if user_uuid is None:
        return None
    cur.execute(
        """
        SELECT account_id, email, full_name, role, email_confirmed, is_logged_in, is_blocked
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


@router.post("/auth/register", status_code=201)
def register(
    payload: RegisterRequest,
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

    clean_name = payload.fullName.strip()
    if not clean_name or len(clean_name) > 200:
        return _err(400, "VALIDATION_ERROR", "ФИО должно быть от 1 до 200 символов", "fullName")

    pwd_hash = _hash_password(payload.password)

    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                auth_err = _check_already_authenticated(cur, x_user_id)
                if auth_err is not None:
                    return auth_err

                cur.execute(
                    "SELECT 1 FROM accounts WHERE LOWER(email) = %s",
                    (clean_email,),
                )
                if cur.fetchone() is not None:
                    return _err(
                        409,
                        "EMAIL_ALREADY_EXISTS",
                        "Такой email уже зарегистрирован",
                        "email",
                    )

                cur.execute(
                    """
                    INSERT INTO accounts (
                        email, password_hash, full_name, role,
                        email_confirmed, is_logged_in, is_blocked
                    )
                    VALUES (%s, %s, %s, 'USER', FALSE, FALSE, FALSE)
                    RETURNING account_id, email
                    """,
                    (clean_email, pwd_hash, clean_name),
                )
                raw_row = cur.fetchone()
    except psycopg.Error:
        return _err(500, "DATABASE_ERROR", "Ошибка при регистрации пользователя")

    if raw_row is None:
        return _err(500, "DATABASE_ERROR", "Не удалось создать учётную запись")

    row = dict(raw_row)
    return JSONResponse(
        status_code=201,
        content={
            "data": {
                "accountId": str(row["account_id"]),
                "email": str(row["email"]),
            }
        },
    )


@router.post("/auth/confirm-email")
def confirm_email(
    payload: ConfirmEmailRequest,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    clean_email = _validate_email(payload.email)
    if clean_email is None:
        return _err(400, "VALIDATION_ERROR", "Email пустой или неверного формата", "email")

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            auth_err = _check_already_authenticated(cur, x_user_id)
            if auth_err is not None:
                return auth_err

            cur.execute(
                """
                SELECT account_id, email_confirmed
                FROM accounts
                WHERE LOWER(email) = %s
                """,
                (clean_email,),
            )
            raw = cur.fetchone()
            if raw is None:
                return _err(
                    404,
                    "ACCOUNT_NOT_FOUND",
                    "Учётной записи с таким email нет",
                    "email",
                )

            acc = dict(raw)
            if bool(acc.get("email_confirmed")):
                return _err(409, "EMAIL_ALREADY_CONFIRMED", "Email уже был подтверждён")

            cur.execute(
                """
                UPDATE accounts
                SET email_confirmed = TRUE
                WHERE account_id = %s
                """,
                (str(acc["account_id"]),),
            )

    return JSONResponse(status_code=200, content={"data": {"emailConfirmed": True}})


@router.post("/auth/login")
def login(
    payload: LoginRequest,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    clean_email = _validate_email(payload.email)
    if clean_email is None or not payload.password:
        return _err(400, "VALIDATION_ERROR", "Переданные данные не прошли проверку")

    pwd_hash = _hash_password(payload.password)

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            auth_err = _check_already_authenticated(cur, x_user_id)
            if auth_err is not None:
                return auth_err

            cur.execute(
                """
                SELECT account_id, email, password_hash, full_name, role,
                       email_confirmed, is_blocked
                FROM accounts
                WHERE LOWER(email) = %s
                """,
                (clean_email,),
            )
            raw_row = cur.fetchone()
            if raw_row is None:
                return _err(401, "INVALID_CREDENTIALS", "Email или пароль неверны")

            row = dict(raw_row)
            if str(row["password_hash"]) != pwd_hash:
                return _err(401, "INVALID_CREDENTIALS", "Email или пароль неверны")

            if not bool(row.get("email_confirmed")):
                return _err(403, "EMAIL_NOT_CONFIRMED", "Email ещё не подтверждён")

            if bool(row.get("is_blocked")):
                return _err(403, "ACCOUNT_BLOCKED", "Учётная запись заблокирована")

            cur.execute(
                """
                UPDATE accounts
                SET is_logged_in = TRUE
                WHERE account_id = %s
                RETURNING account_id, email, full_name, role
                """,
                (str(row["account_id"]),),
            )
            updated = cur.fetchone()

    if updated is None:
        return _err(500, "DATABASE_ERROR", "Не удалось обновить состояние входа")

    acc = dict(updated)
    return JSONResponse(
        status_code=200,
        content={
            "data": {
                "id": str(acc["account_id"]),
                "email": str(acc["email"]),
                "fullName": str(acc["full_name"]),
                "role": str(acc["role"]),
            }
        },
    )


@router.post("/auth/password-reset")
def password_reset(
    payload: PasswordResetRequest,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    clean_email = _validate_email(payload.email)
    if clean_email is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат email", "email")

    if not _validate_password_strength(payload.newPassword):
        return _err(
            400,
            "VALIDATION_ERROR",
            "Новый пароль должен быть от 8 до 128 символов и содержать минимум одну букву и одну цифру",
            "newPassword",
        )

    new_hash = _hash_password(payload.newPassword)

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            auth_err = _check_already_authenticated(cur, x_user_id)
            if auth_err is not None:
                return auth_err

            cur.execute(
                """
                SELECT account_id, email_confirmed
                FROM accounts
                WHERE LOWER(email) = %s
                """,
                (clean_email,),
            )
            raw = cur.fetchone()
            if raw is None:
                return _err(404, "ACCOUNT_NOT_FOUND", "Учётной записи нет", "email")

            acc = dict(raw)
            if not bool(acc.get("email_confirmed")):
                return _err(403, "EMAIL_NOT_CONFIRMED", "Email учётной записи не подтверждён")

            cur.execute(
                """
                UPDATE accounts
                SET password_hash = %s, is_logged_in = FALSE
                WHERE account_id = %s
                """,
                (new_hash, str(acc["account_id"])),
            )

    return JSONResponse(status_code=200, content={"data": {"passwordChanged": True}})


@router.post("/auth/logout")
def logout(x_user_id: Optional[str] = Header(default=None, alias="X-User-Id")) -> JSONResponse:
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            acc = _get_logged_in_account(cur, x_user_id)
            if acc is None:
                return _err(401, "UNAUTHORIZED", "Требуется авторизация")

            cur.execute(
                """
                UPDATE accounts
                SET is_logged_in = FALSE
                WHERE account_id = %s
                """,
                (str(acc["account_id"]),),
            )

    return JSONResponse(status_code=200, content={"data": {"loggedOut": True}})


@router.get("/account")
def get_account(x_user_id: Optional[str] = Header(default=None, alias="X-User-Id")) -> JSONResponse:
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            acc = _get_logged_in_account(cur, x_user_id)
            if acc is None:
                return _err(401, "UNAUTHORIZED", "Требуется авторизация")

    return JSONResponse(
        status_code=200,
        content={
            "data": {
                "id": str(acc["account_id"]),
                "email": str(acc["email"]),
                "fullName": str(acc["full_name"]),
                "role": str(acc["role"]),
                "emailConfirmed": bool(acc.get("email_confirmed", False)),
            }
        },
    )