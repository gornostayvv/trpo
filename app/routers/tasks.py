import uuid
from typing import Any, Dict, Optional

import psycopg
from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.db import get_db_connection

router = APIRouter(prefix="/api/v1/tasks", tags=["Tasks"])


class TaskCreateRequest(BaseModel):
    statusId: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1, max_length=200)


class TaskUpdateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    description: Optional[str] = Field(default=None, max_length=2000)


class TaskAssigneeRequest(BaseModel):
    assigneeId: str = Field(..., min_length=1)


class TaskStatusRequest(BaseModel):
    statusId: str = Field(..., min_length=1)


class TaskSprintRequest(BaseModel):
    sprintId: str = Field(..., min_length=1)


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
    if raw_id is None:
        return None
    cleaned = raw_id.strip()
    if not cleaned:
        return None
    try:
        return uuid.UUID(cleaned)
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


def _task_name_exists_on_board(
    cur: Any,
    status_id: str,
    name: str,
    exclude_task_id: Optional[str] = None,
) -> bool:
    cur.execute("SELECT board_id FROM statuses WHERE status_id = %s", (status_id,))
    st_row = cur.fetchone()
    if st_row is None:
        return False
    board_id = str(dict(st_row)["board_id"])

    if exclude_task_id is not None:
        cur.execute(
            """
            SELECT 1
            FROM tasks t
            JOIN statuses s ON s.status_id = t.status_id
            WHERE s.board_id = %s
              AND LOWER(t.name) = LOWER(%s)
              AND t.task_id <> %s
            """,
            (board_id, name, exclude_task_id),
        )
    else:
        cur.execute(
            """
            SELECT 1
            FROM tasks t
            JOIN statuses s ON s.status_id = t.status_id
            WHERE s.board_id = %s
              AND LOWER(t.name) = LOWER(%s)
            """,
            (board_id, name),
        )
    return cur.fetchone() is not None


@router.post("", status_code=201)
def create_task(
    payload: TaskCreateRequest,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    status_uuid = _parse_uuid(payload.statusId)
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

                cur.execute(
                    "SELECT status_id FROM statuses WHERE status_id = %s",
                    (str(status_uuid),),
                )
                if cur.fetchone() is None:
                    return _err(404, "STATUS_NOT_FOUND", "Статуса с таким id нет", "statusId")

                if _task_name_exists_on_board(cur, str(status_uuid), clean_name):
                    return _err(
                        409,
                        "TASK_ALREADY_EXISTS",
                        "Задача с таким названием на доске уже есть",
                        "name",
                    )

                cur.execute(
                    """
                    INSERT INTO tasks (status_id, name)
                    VALUES (%s, %s)
                    RETURNING task_id, status_id, name
                    """,
                    (str(status_uuid), clean_name),
                )
                raw_row = cur.fetchone()
    except psycopg.errors.UniqueViolation:
        return _err(
            409,
            "TASK_ALREADY_EXISTS",
            "Задача с таким названием на доске уже есть",
            "name",
        )
    except psycopg.Error:
        return _err(500, "DATABASE_ERROR", "Ошибка при создании задачи")

    if raw_row is None:
        return _err(500, "DATABASE_ERROR", "Не удалось создать задачу")

    row = dict(raw_row)
    return JSONResponse(
        status_code=201,
        content={
            "data": {
                "id": str(row["task_id"]),
                "statusId": str(row["status_id"]),
                "name": str(row["name"]),
            }
        },
    )


@router.patch("/{task_id}")
def update_task(
    task_id: str,
    payload: TaskUpdateRequest,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    task_uuid = _parse_uuid(task_id)
    if task_uuid is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат taskId", "taskId")

    clean_name = payload.name.strip()
    if not clean_name or len(clean_name) > 100:
        return _err(400, "VALIDATION_ERROR", "Название должно быть от 1 до 100 символов", "name")

    if payload.description is not None and len(payload.description) > 2000:
        return _err(
            400,
            "VALIDATION_ERROR",
            "Описание не должно превышать 2000 символов",
            "description",
        )

    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                actor = _require_auth(cur, x_user_id)
                if actor is None:
                    return _err(401, "UNAUTHORIZED", "Требуется авторизация")
                if not _is_operator_or_admin(actor):
                    return _err(403, "FORBIDDEN", "Действие недоступно текущей роли")

                cur.execute(
                    "SELECT task_id, status_id FROM tasks WHERE task_id = %s",
                    (str(task_uuid),),
                )
                existing_raw = cur.fetchone()
                if existing_raw is None:
                    return _err(404, "TASK_NOT_FOUND", "Задачи с таким id нет", "taskId")

                existing = dict(existing_raw)
                if _task_name_exists_on_board(
                    cur,
                    str(existing["status_id"]),
                    clean_name,
                    exclude_task_id=str(task_uuid),
                ):
                    return _err(
                        409,
                        "TASK_ALREADY_EXISTS",
                        "Задача с таким названием на доске уже есть",
                        "name",
                    )

                cur.execute(
                    """
                    UPDATE tasks
                    SET name = %s,
                        description = %s
                    WHERE task_id = %s
                    RETURNING task_id, name, description
                    """,
                    (clean_name, payload.description, str(task_uuid)),
                )
                updated = cur.fetchone()
    except psycopg.errors.UniqueViolation:
        return _err(
            409,
            "TASK_ALREADY_EXISTS",
            "Задача с таким названием на доске уже есть",
            "name",
        )
    except psycopg.Error:
        return _err(500, "DATABASE_ERROR", "Ошибка при обновлении задачи")

    if updated is None:
        return _err(500, "DATABASE_ERROR", "Не удалось обновить задачу")

    row = dict(updated)
    return JSONResponse(
        status_code=200,
        content={
            "data": {
                "id": str(row["task_id"]),
                "name": str(row["name"]),
                "description": row.get("description"),
            }
        },
    )


@router.patch("/{task_id}/assignee")
def assign_task(
    task_id: str,
    payload: TaskAssigneeRequest,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    task_uuid = _parse_uuid(task_id)
    if task_uuid is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат taskId", "taskId")

    assignee_uuid = _parse_uuid(payload.assigneeId)
    if assignee_uuid is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат assigneeId", "assigneeId")

    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                actor = _require_auth(cur, x_user_id)
                if actor is None:
                    return _err(401, "UNAUTHORIZED", "Требуется авторизация")
                if not _is_operator_or_admin(actor):
                    return _err(403, "FORBIDDEN", "Действие недоступно текущей роли")

                cur.execute("SELECT task_id FROM tasks WHERE task_id = %s", (str(task_uuid),))
                if cur.fetchone() is None:
                    return _err(404, "TASK_NOT_FOUND", "Задачи с таким id нет", "taskId")

                cur.execute(
                    "SELECT account_id FROM accounts WHERE account_id = %s",
                    (str(assignee_uuid),),
                )
                if cur.fetchone() is None:
                    return _err(
                        404,
                        "ACCOUNT_NOT_FOUND",
                        "Пользователя с таким assigneeId нет",
                        "assigneeId",
                    )

                cur.execute(
                    """
                    UPDATE tasks
                    SET assignee_id = %s
                    WHERE task_id = %s
                    RETURNING task_id, assignee_id
                    """,
                    (str(assignee_uuid), str(task_uuid)),
                )
                updated = cur.fetchone()
    except psycopg.Error:
        return _err(500, "DATABASE_ERROR", "Ошибка при назначении исполнителя")

    if updated is None:
        return _err(500, "DATABASE_ERROR", "Не удалось назначить исполнителя")

    row = dict(updated)
    return JSONResponse(
        status_code=200,
        content={
            "data": {
                "taskId": str(row["task_id"]),
                "assigneeId": str(row["assignee_id"]),
            }
        },
    )


@router.patch("/{task_id}/status")
def change_task_status(
    task_id: str,
    payload: TaskStatusRequest,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    task_uuid = _parse_uuid(task_id)
    if task_uuid is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат taskId", "taskId")

    status_uuid = _parse_uuid(payload.statusId)
    if status_uuid is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат statusId", "statusId")

    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                actor = _require_auth(cur, x_user_id)
                if actor is None:
                    return _err(401, "UNAUTHORIZED", "Требуется авторизация")

                cur.execute("SELECT task_id, name FROM tasks WHERE task_id = %s", (str(task_uuid),))
                task_raw = cur.fetchone()
                if task_raw is None:
                    return _err(404, "TASK_NOT_FOUND", "Задачи с таким id нет", "taskId")

                cur.execute(
                    "SELECT status_id FROM statuses WHERE status_id = %s",
                    (str(status_uuid),),
                )
                if cur.fetchone() is None:
                    return _err(404, "STATUS_NOT_FOUND", "Статуса с таким id нет", "statusId")

                task_name = str(dict(task_raw)["name"])
                if _task_name_exists_on_board(
                    cur,
                    str(status_uuid),
                    task_name,
                    exclude_task_id=str(task_uuid),
                ):
                    return _err(
                        409,
                        "TASK_ALREADY_EXISTS",
                        "Задача с таким названием на доске уже есть",
                        "name",
                    )

                cur.execute(
                    """
                    UPDATE tasks
                    SET status_id = %s
                    WHERE task_id = %s
                    RETURNING task_id, status_id
                    """,
                    (str(status_uuid), str(task_uuid)),
                )
                updated = cur.fetchone()
    except psycopg.errors.UniqueViolation:
        return _err(
            409,
            "TASK_ALREADY_EXISTS",
            "Задача с таким названием на доске уже есть",
            "name",
        )
    except psycopg.Error:
        return _err(500, "DATABASE_ERROR", "Ошибка при изменении статуса задачи")

    if updated is None:
        return _err(500, "DATABASE_ERROR", "Не удалось изменить статус задачи")

    row = dict(updated)
    return JSONResponse(
        status_code=200,
        content={
            "data": {
                "taskId": str(row["task_id"]),
                "statusId": str(row["status_id"]),
            }
        },
    )


@router.patch("/{task_id}/sprint")
def assign_task_sprint(
    task_id: str,
    payload: TaskSprintRequest,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    task_uuid = _parse_uuid(task_id)
    if task_uuid is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат taskId", "taskId")

    sprint_uuid = _parse_uuid(payload.sprintId)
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

                cur.execute("SELECT task_id FROM tasks WHERE task_id = %s", (str(task_uuid),))
                if cur.fetchone() is None:
                    return _err(404, "TASK_NOT_FOUND", "Задачи с таким id нет", "taskId")

                cur.execute(
                    "SELECT sprint_id FROM sprints WHERE sprint_id = %s",
                    (str(sprint_uuid),),
                )
                if cur.fetchone() is None:
                    return _err(404, "SPRINT_NOT_FOUND", "Спринта с таким id нет", "sprintId")

                cur.execute(
                    """
                    UPDATE tasks
                    SET sprint_id = %s
                    WHERE task_id = %s
                    RETURNING task_id, sprint_id
                    """,
                    (str(sprint_uuid), str(task_uuid)),
                )
                updated = cur.fetchone()
    except psycopg.Error:
        return _err(500, "DATABASE_ERROR", "Ошибка при назначении спринта")

    if updated is None:
        return _err(500, "DATABASE_ERROR", "Не удалось назначить спринт")

    row = dict(updated)
    return JSONResponse(
        status_code=200,
        content={
            "data": {
                "taskId": str(row["task_id"]),
                "sprintId": str(row["sprint_id"]),
            }
        },
    )


@router.get("/{task_id}")
def get_task(
    task_id: str,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    task_uuid = _parse_uuid(task_id)
    if task_uuid is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат taskId", "taskId")

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            actor = _require_auth(cur, x_user_id)
            if actor is None:
                return _err(401, "UNAUTHORIZED", "Требуется авторизация")

            cur.execute(
                """
                SELECT task_id, name, description, status_id, sprint_id, assignee_id
                FROM tasks
                WHERE task_id = %s
                """,
                (str(task_uuid),),
            )
            row = cur.fetchone()

    if row is None:
        return _err(404, "TASK_NOT_FOUND", "Задачи с таким id нет", "taskId")

    data = dict(row)
    return JSONResponse(
        status_code=200,
        content={
            "data": {
                "id": str(data["task_id"]),
                "name": str(data["name"]),
                "description": data.get("description"),
                "statusId": str(data["status_id"]),
                "sprintId": str(data["sprint_id"]) if data.get("sprint_id") is not None else None,
                "assigneeId": str(data["assignee_id"]) if data.get("assignee_id") is not None else None,
            }
        },
    )


@router.delete("/{task_id}")
def delete_task(
    task_id: str,
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
) -> JSONResponse:
    task_uuid = _parse_uuid(task_id)
    if task_uuid is None:
        return _err(400, "VALIDATION_ERROR", "Некорректный формат taskId", "taskId")

    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                actor = _require_auth(cur, x_user_id)
                if actor is None:
                    return _err(401, "UNAUTHORIZED", "Требуется авторизация")
                if not _is_operator_or_admin(actor):
                    return _err(403, "FORBIDDEN", "Действие недоступно текущей роли")

                cur.execute("SELECT task_id FROM tasks WHERE task_id = %s", (str(task_uuid),))
                if cur.fetchone() is None:
                    return _err(404, "TASK_NOT_FOUND", "Задачи с таким id нет", "taskId")

                cur.execute("DELETE FROM tasks WHERE task_id = %s", (str(task_uuid),))
    except psycopg.Error:
        return _err(500, "DATABASE_ERROR", "Ошибка при удалении задачи")

    return JSONResponse(status_code=200, content={"data": {"deleted": True}})