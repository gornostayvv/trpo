import uuid
from typing import Any, Dict, Optional

import psycopg
from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.db import get_db_connection

router = APIRouter(prefix="/api/v1/boards", tags=["Boards"])


class BoardPayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)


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


def _parse_uuid(raw_id: Optional[str]) -> Optional[uuid.UUID]:
    if not raw_id:
        return None
    try:
        return uuid.UUID(raw_id.strip())
    except ValueError:
        return None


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
def list_boards(
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            if x_user_id is not None and _parse_uuid(x_user_id) is None:
                return _err(400, "VALIDATION_ERROR", "Некорректный формат X-User-Id", "X-User-Id")

            cur.execute("SELECT board_id, name FROM boards ORDER BY created_at ASC")
            rows = [dict(r) for r in cur.fetchall()]

    return JSONResponse(
        status_code=200,
        content={
            "data": [
                {"id": str(row["board_id"]), "name": str(row["name"])}
                for row in rows
            ]
        },
    )


@router.post("", status_code=201)
def create_board(
    payload: BoardPayload,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    clean_name = payload.name.strip()
    if not clean_name or len(clean_name) > 200:
        return _err(400, "VALIDATION_ERROR", "Название доски должно быть от 1 до 200 символов", "name")

    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                actor = _require_auth(cur, x_user_id)
                if actor is None:
                    return _err(401, "UNAUTHORIZED", "Требуется авторизация")
                if str(actor.get("role")) != "ADMIN":
                    return _err(403, "FORBIDDEN", "Действие недоступно текущей роли")

                cur.execute(
                    "SELECT 1 FROM boards WHERE LOWER(name) = LOWER(%s)",
                    (clean_name,),
                )
                if cur.fetchone() is not None:
                    return _err(
                        409,
                        "BOARD_ALREADY_EXISTS",
                        "Доска с таким названием уже существует",
                        "name",
                    )

                cur.execute(
                    """
                    INSERT INTO boards (name)
                    VALUES (%s)
                    RETURNING board_id, name, created_at
                    """,
                    (clean_name,),
                )
                raw_row = cur.fetchone()
    except psycopg.Error:
        return _err(500, "DATABASE_ERROR", "Ошибка при создании доски")

    if raw_row is None:
        return _err(500, "DATABASE_ERROR", "Не удалось создать доску")

    row = dict(raw_row)
    created_at_str = row["created_at"].isoformat() if row.get("created_at") is not None else ""

    return JSONResponse(
        status_code=201,
        content={
            "data": {
                "id": str(row["board_id"]),
                "name": str(row["name"]),
                "createdAt": created_at_str,
            }
        },
    )


@router.patch("/{board_id}")
def update_board(
    board_id: str,
    payload: BoardPayload,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    board_uuid = _parse_uuid(board_id)
    if board_uuid is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат boardId", "boardId")

    clean_name = payload.name.strip()
    if not clean_name or len(clean_name) > 200:
        return _err(400, "VALIDATION_ERROR", "Название доски должно быть от 1 до 200 символов", "name")

    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                actor = _require_auth(cur, x_user_id)
                if actor is None:
                    return _err(401, "UNAUTHORIZED", "Требуется авторизация")
                if str(actor.get("role")) != "ADMIN":
                    return _err(403, "FORBIDDEN", "Действие недоступно текущей роли")

                cur.execute(
                    "SELECT board_id FROM boards WHERE board_id = %s",
                    (str(board_uuid),),
                )
                if cur.fetchone() is None:
                    return _err(404, "BOARD_NOT_FOUND", "Доски с таким id нет", "boardId")

                cur.execute(
                    """
                    UPDATE boards
                    SET name = %s
                    WHERE board_id = %s
                    RETURNING board_id, name, created_at
                    """,
                    (clean_name, str(board_uuid)),
                )
                raw_row = cur.fetchone()
    except psycopg.Error:
        return _err(500, "DATABASE_ERROR", "Ошибка при обновлении доски")

    if raw_row is None:
        return _err(500, "DATABASE_ERROR", "Не удалось обновить доску")

    row = dict(raw_row)
    created_at_str = row["created_at"].isoformat() if row.get("created_at") is not None else ""

    return JSONResponse(
        status_code=200,
        content={
            "data": {
                "id": str(row["board_id"]),
                "name": str(row["name"]),
                "createdAt": created_at_str,
            }
        },
    )


@router.delete("/{board_id}")
def delete_board(
    board_id: str,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    board_uuid = _parse_uuid(board_id)
    if board_uuid is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат boardId", "boardId")

    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                actor = _require_auth(cur, x_user_id)
                if actor is None:
                    return _err(401, "UNAUTHORIZED", "Требуется авторизация")
                if str(actor.get("role")) != "ADMIN":
                    return _err(403, "FORBIDDEN", "Действие недоступно текущей роли")

                cur.execute(
                    "SELECT board_id FROM boards WHERE board_id = %s",
                    (str(board_uuid),),
                )
                if cur.fetchone() is None:
                    return _err(404, "BOARD_NOT_FOUND", "Доски с таким id нет", "boardId")

                cur.execute(
                    "DELETE FROM boards WHERE board_id = %s",
                    (str(board_uuid),),
                )
    except psycopg.Error:
        return _err(500, "DATABASE_ERROR", "Ошибка при удалении доски")

    return JSONResponse(status_code=200, content={"data": {"deleted": True}})


@router.get("/{board_id}/completion")
def board_completion(board_id: str) -> JSONResponse:
    board_uuid = _parse_uuid(board_id)
    if board_uuid is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат boardId", "boardId")

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT board_id FROM boards WHERE board_id = %s",
                (str(board_uuid),),
            )
            if cur.fetchone() is None:
                return _err(404, "BOARD_NOT_FOUND", "Доски с таким id нет", "boardId")

            cur.execute(
                """
                SELECT
                    COUNT(t.task_id) AS total_tasks,
                    COUNT(t.task_id) FILTER (WHERE s.is_completed = TRUE) AS completed_tasks
                FROM statuses s
                LEFT JOIN tasks t ON t.status_id = s.status_id
                WHERE s.board_id = %s
                """,
                (str(board_uuid),),
            )
            raw_stats = cur.fetchone()

    stats = dict(raw_stats) if raw_stats is not None else {}
    total = int(stats.get("total_tasks") or 0)
    completed = int(stats.get("completed_tasks") or 0)
    percent = round((completed / total) * 100, 2) if total > 0 else 0

    return JSONResponse(
        status_code=200,
        content={
            "data": {
                "boardId": str(board_uuid),
                "totalTasks": total,
                "completedTasks": completed,
                "percent": percent,
            }
        },
    )