import uuid
from typing import Any, Dict, Optional

import psycopg
from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.db import get_db_connection

router = APIRouter(prefix="/api/v1", tags=["Statuses & Sprints"])


class NamePayload(BaseModel):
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


def _is_operator_or_admin(acc: Dict[str, Any]) -> bool:
    return str(acc.get("role")) in ("OPERATOR", "ADMIN")


# --- STATUSES ---


@router.post("/boards/{board_id}/statuses", status_code=201)
def create_status(
    board_id: str,
    payload: NamePayload,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    board_uuid = _parse_uuid(board_id)
    if board_uuid is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат boardId", "boardId")

    clean_name = payload.name.strip()
    if not clean_name or len(clean_name) > 200:
        return _err(400, "VALIDATION_ERROR", "Название должно быть от 1 до 200 символов", "name")

    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                actor = _require_auth(cur, x_user_id)
                if actor is None:
                    return _err(401, "UNAUTHORIZED", "Требуется авторизация")
                if not _is_operator_or_admin(actor):
                    return _err(403, "FORBIDDEN", "Действие недоступно текущей роли")

                cur.execute("SELECT board_id FROM boards WHERE board_id = %s", (str(board_uuid),))
                if cur.fetchone() is None:
                    return _err(404, "BOARD_NOT_FOUND", "Доски с таким id нет", "boardId")

                cur.execute(
                    """
                    SELECT 1 FROM statuses
                    WHERE board_id = %s AND LOWER(name) = LOWER(%s)
                    """,
                    (str(board_uuid), clean_name),
                )
                if cur.fetchone() is not None:
                    return _err(
                        409,
                        "STATUS_ALREADY_EXISTS",
                        "Статус с таким названием на доске уже есть",
                        "name",
                    )

                cur.execute(
                    """
                    INSERT INTO statuses (board_id, name, is_completed)
                    VALUES (%s, %s, FALSE)
                    RETURNING status_id, board_id, name
                    """,
                    (str(board_uuid), clean_name),
                )
                raw_row = cur.fetchone()
    except psycopg.Error:
        return _err(500, "DATABASE_ERROR", "Ошибка при создании статуса")

    if raw_row is None:
        return _err(500, "DATABASE_ERROR", "Не удалось создать статус")

    row = dict(raw_row)
    return JSONResponse(
        status_code=201,
        content={
            "data": {
                "id": str(row["status_id"]),
                "boardId": str(row["board_id"]),
                "name": str(row["name"]),
            }
        },
    )


@router.patch("/statuses/{status_id}")
def update_status(
    status_id: str,
    payload: NamePayload,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    status_uuid = _parse_uuid(status_id)
    if status_uuid is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат statusId", "statusId")

    clean_name = payload.name.strip()
    if not clean_name or len(clean_name) > 200:
        return _err(400, "VALIDATION_ERROR", "Название должно быть от 1 до 200 символов", "name")

    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                actor = _require_auth(cur, x_user_id)
                if actor is None:
                    return _err(401, "UNAUTHORIZED", "Требуется авторизация")
                if not _is_operator_or_admin(actor):
                    return _err(403, "FORBIDDEN", "Действие недоступно текущей роли")

                cur.execute("SELECT status_id FROM statuses WHERE status_id = %s", (str(status_uuid),))
                if cur.fetchone() is None:
                    return _err(404, "STATUS_NOT_FOUND", "Статуса с таким id нет", "statusId")

                cur.execute(
                    """
                    UPDATE statuses
                    SET name = %s
                    WHERE status_id = %s
                    RETURNING status_id, name, updated_at
                    """,
                    (clean_name, str(status_uuid)),
                )
                updated = cur.fetchone()
    except psycopg.Error:
        return _err(500, "DATABASE_ERROR", "Ошибка при обновлении статуса")

    if updated is None:
        return _err(500, "DATABASE_ERROR", "Не удалось обновить статус")

    row = dict(updated)
    updated_at_str = row["updated_at"].isoformat() if row.get("updated_at") is not None else ""

    return JSONResponse(
        status_code=200,
        content={
            "data": {
                "id": str(row["status_id"]),
                "name": str(row["name"]),
                "updatedAt": updated_at_str,
            }
        },
    )


@router.delete("/statuses/{status_id}")
def delete_status(
    status_id: str,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    status_uuid = _parse_uuid(status_id)
    if status_uuid is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат statusId", "statusId")

    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                actor = _require_auth(cur, x_user_id)
                if actor is None:
                    return _err(401, "UNAUTHORIZED", "Требуется авторизация")
                if not _is_operator_or_admin(actor):
                    return _err(403, "FORBIDDEN", "Действие недоступно текущей роли")

                cur.execute("SELECT status_id FROM statuses WHERE status_id = %s", (str(status_uuid),))
                if cur.fetchone() is None:
                    return _err(404, "STATUS_NOT_FOUND", "Статуса с таким id нет", "statusId")

                cur.execute("DELETE FROM statuses WHERE status_id = %s", (str(status_uuid),))
    except psycopg.Error:
        return _err(500, "DATABASE_ERROR", "Ошибка при удалении статуса")

    return JSONResponse(status_code=200, content={"data": {"deleted": True}})


@router.get("/statuses/{status_id}/share")
def status_share(
    status_id: str,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    status_uuid = _parse_uuid(status_id)
    if status_uuid is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат statusId", "statusId")

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            actor = _require_auth(cur, x_user_id)
            if actor is None:
                return _err(401, "UNAUTHORIZED", "Требуется авторизация")

            cur.execute(
                "SELECT status_id, board_id FROM statuses WHERE status_id = %s",
                (str(status_uuid),),
            )
            st_raw = cur.fetchone()
            if st_raw is None:
                return _err(404, "STATUS_NOT_FOUND", "Статуса с таким id нет", "statusId")

            board_id = str(dict(st_raw)["board_id"])

            cur.execute(
                """
                SELECT
                    COUNT(t.task_id) AS total_tasks,
                    COUNT(t.task_id) FILTER (WHERE t.status_id = %s) AS status_tasks
                FROM statuses s
                LEFT JOIN tasks t ON t.status_id = s.status_id
                WHERE s.board_id = %s
                """,
                (str(status_uuid), board_id),
            )
            stats_raw = cur.fetchone()

    stats = dict(stats_raw) if stats_raw is not None else {}
    total = int(stats.get("total_tasks") or 0)
    in_status = int(stats.get("status_tasks") or 0)
    percent = round((in_status / total) * 100, 2) if total > 0 else 0

    return JSONResponse(
        status_code=200,
        content={
            "data": {
                "statusId": str(status_uuid),
                "totalTasks": total,
                "statusTasks": in_status,
                "percent": percent,
            }
        },
    )


# --- SPRINTS ---


@router.post("/boards/{board_id}/sprints", status_code=201)
def create_sprint(
    board_id: str,
    payload: NamePayload,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    board_uuid = _parse_uuid(board_id)
    if board_uuid is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат boardId", "boardId")

    clean_name = payload.name.strip()
    if not clean_name or len(clean_name) > 200:
        return _err(400, "VALIDATION_ERROR", "Название должно быть от 1 до 200 символов", "name")

    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                actor = _require_auth(cur, x_user_id)
                if actor is None:
                    return _err(401, "UNAUTHORIZED", "Требуется авторизация")
                if not _is_operator_or_admin(actor):
                    return _err(403, "FORBIDDEN", "Действие недоступно текущей роли")

                cur.execute("SELECT board_id FROM boards WHERE board_id = %s", (str(board_uuid),))
                if cur.fetchone() is None:
                    return _err(404, "BOARD_NOT_FOUND", "Доски с таким id нет", "boardId")

                cur.execute(
                    """
                    SELECT 1 FROM sprints
                    WHERE board_id = %s AND LOWER(name) = LOWER(%s)
                    """,
                    (str(board_uuid), clean_name),
                )
                if cur.fetchone() is not None:
                    return _err(
                        409,
                        "SPRINT_ALREADY_EXISTS",
                        "Спринт с таким названием на доске уже есть",
                        "name",
                    )

                cur.execute(
                    """
                    INSERT INTO sprints (board_id, name)
                    VALUES (%s, %s)
                    RETURNING sprint_id, board_id, name
                    """,
                    (str(board_uuid), clean_name),
                )
                raw_row = cur.fetchone()
    except psycopg.Error:
        return _err(500, "DATABASE_ERROR", "Ошибка при создании спринта")

    if raw_row is None:
        return _err(500, "DATABASE_ERROR", "Не удалось создать спринт")

    row = dict(raw_row)
    return JSONResponse(
        status_code=201,
        content={
            "data": {
                "id": str(row["sprint_id"]),
                "boardId": str(row["board_id"]),
                "name": str(row["name"]),
            }
        },
    )


@router.delete("/sprints/{sprint_id}")
def delete_sprint(
    sprint_id: str,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    sprint_uuid = _parse_uuid(sprint_id)
    if sprint_uuid is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат sprintId", "sprintId")

    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                actor = _require_auth(cur, x_user_id)
                if actor is None:
                    return _err(401, "UNAUTHORIZED", "Требуется авторизация")
                if not _is_operator_or_admin(actor):
                    return _err(403, "FORBIDDEN", "Действие недоступно текущей роли")

                cur.execute("SELECT sprint_id FROM sprints WHERE sprint_id = %s", (str(sprint_uuid),))
                if cur.fetchone() is None:
                    return _err(404, "SPRINT_NOT_FOUND", "Спринта с таким id нет", "sprintId")

                cur.execute("DELETE FROM sprints WHERE sprint_id = %s", (str(sprint_uuid),))
    except psycopg.Error:
        return _err(500, "DATABASE_ERROR", "Ошибка при удалении спринта")

    return JSONResponse(status_code=200, content={"data": {"deleted": True}})


@router.get("/sprints/{sprint_id}/completion")
def sprint_completion(
    sprint_id: str,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    sprint_uuid = _parse_uuid(sprint_id)
    if sprint_uuid is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат sprintId", "sprintId")

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            actor = _require_auth(cur, x_user_id)
            if actor is None:
                return _err(401, "UNAUTHORIZED", "Требуется авторизация")

            cur.execute("SELECT sprint_id FROM sprints WHERE sprint_id = %s", (str(sprint_uuid),))
            if cur.fetchone() is None:
                return _err(404, "SPRINT_NOT_FOUND", "Спринта с таким id нет", "sprintId")

            cur.execute(
                """
                SELECT
                    COUNT(t.task_id) AS total_tasks,
                    COUNT(t.task_id) FILTER (WHERE s.is_completed = TRUE) AS completed_tasks
                FROM tasks t
                JOIN statuses s ON s.status_id = t.status_id
                WHERE t.sprint_id = %s
                """,
                (str(sprint_uuid),),
            )
            stats_raw = cur.fetchone()

    stats = dict(stats_raw) if stats_raw is not None else {}
    total = int(stats.get("total_tasks") or 0)
    completed = int(stats.get("completed_tasks") or 0)
    percent = round((completed / total) * 100, 2) if total > 0 else 0

    return JSONResponse(
        status_code=200,
        content={
            "data": {
                "sprintId": str(sprint_uuid),
                "totalTasks": total,
                "completedTasks": completed,
                "percent": percent,
            }
        },
    )