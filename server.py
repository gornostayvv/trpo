from __future__ import annotations
from typing import Any
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
import uvicorn

app = FastAPI(title="ТРПО — Лабораторная работа №3 (Вариант 9)")

def merge_sort_strings(arr: list[str], case_sensitive: bool = True) -> list[str]:
    if len(arr) <= 1:
        return arr[:]

    mid = len(arr) // 2
    left_half = merge_sort_strings(arr[:mid], case_sensitive)
    right_half = merge_sort_strings(arr[mid:], case_sensitive)

    return _merge(left_half, right_half, case_sensitive)


def _merge(left: list[str], right: list[str], case_sensitive: bool) -> list[str]:
    result: list[str] = []
    i = 0
    j = 0

    while i < len(left) and j < len(right):
        left_val = left[i] if case_sensitive else left[i].lower()
        right_val = right[j] if case_sensitive else right[j].lower()

        if left_val <= right_val:
            result.append(left[i])
            i += 1
        else:
            result.append(right[j])
            j += 1

    result.extend(left[i:])
    result.extend(right[j:])
    return result


def error_response(status_code: int, code: str, message: str, details: list[str] | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": code,
                "message": message,
                "details": details or []
            }
        }
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    return error_response(
        status_code=400,
        code="VALIDATION_ERROR",
        message="Некорректный формат JSON в теле запроса",
        details=[str(err["msg"]) for err in exc.errors()]
    )


@app.post("/api/v1/algorithms/sort-strings")
async def sort_strings_endpoint(request: Request) -> JSONResponse:
    try:
        payload: Any = await request.json()
    except Exception:
        return error_response(400, "VALIDATION_ERROR", "Тело запроса должно быть валидным JSON")

    if not isinstance(payload, dict):
        return error_response(400, "VALIDATION_ERROR", "Ожидается JSON-объект")

    if "items" not in payload:
        return error_response(
            400,
            "VALIDATION_ERROR",
            "Отсутствует обязательное поле 'items'",
            ["field 'items' is required"]
        )

    items = payload["items"]
    if not isinstance(items, list):
        return error_response(
            400,
            "VALIDATION_ERROR",
            "Поле 'items' должно быть одномерным массивом строк",
            ["field 'items' must be an array"]
        )

    if len(items) == 0:
        return error_response(
            400,
            "VALIDATION_ERROR",
            "Массив строк не может быть пустым",
            ["field 'items' must contain at least 1 element"]
        )

    invalid_indices = [
        f"items[{idx}] имеет тип {type(val).__name__}, ожидается str"
        for idx, val in enumerate(items)
        if not isinstance(val, str)
    ]
    if invalid_indices:
        return error_response(
            400,
            "VALIDATION_ERROR",
            "Все элементы вектора должны быть строками",
            invalid_indices
        )

    case_sensitive = payload.get("caseSensitive", True)
    if not isinstance(case_sensitive, bool):
        return error_response(
            400,
            "VALIDATION_ERROR",
            "Поле 'caseSensitive' должно иметь логический тип (boolean)",
            ["field 'caseSensitive' must be boolean"]
        )

    sorted_items = merge_sort_strings(items, case_sensitive=case_sensitive)

    print("\n--- [СЕРВЕР] Получен вектор строк ---")
    print("Исходный массив:", items)
    print("Отсортированный массив:", sorted_items)
    print("-------------------------------------\n")

    return JSONResponse(
        status_code=200,
        content={
            "data": {
                "algorithm": "Merge Sort",
                "originalCount": len(items),
                "sortedItems": sorted_items
            }
        }
    )


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)