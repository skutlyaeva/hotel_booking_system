import os
from collections.abc import Iterator
from typing import Annotated

import psycopg
from fastapi import Depends, Request
from fastapi.responses import JSONResponse
from psycopg.rows import dict_row


def open_database() -> psycopg.Connection:
    # При пустом DSN psycopg использует PGHOST, PGPORT, PGDATABASE, PGUSER и PGPASSWORD.
    return psycopg.connect(
        os.environ.get("DATABASE_URL", ""),
        row_factory=dict_row,
        options="-c timezone=Europe/Moscow -c statement_timeout=15000 -c lock_timeout=5000",
    )


def get_database() -> Iterator[psycopg.Connection]:
    # Контекст подключения фиксирует транзакцию после успешной операции.
    # Исключение вызывает откат, в том числе для запросов из нескольких SQL-команд.
    with open_database() as connection:
        yield connection


Database = Annotated[psycopg.Connection, Depends(get_database)]


async def database_error(request: Request, error: psycopg.Error) -> JSONResponse:
    state = error.sqlstate
    primary = error.diag.message_primary
    if state == "P0002":
        status, message = 404, primary or "Запись не найдена"
    elif state == "P0001":
        status, message = 409, primary or "Операция недоступна для текущего состояния"
    elif state == "22023":
        status, message = 422, primary or "Неверные данные операции"
    elif state in ("23502", "23514", "22003", "22007"):
        status, message = 422, "Значения не прошли проверку базы данных"
    elif state == "23505":
        status, message = 409, "Такая запись уже существует"
    elif state == "23503":
        status, message = 409, "Связанная запись отсутствует или ещё используется"
    elif state in ("40001", "40P01", "55P03", "57014"):
        status, message = 503, "Операцию прервала параллельная работа. Попробуйте снова"
    elif isinstance(error, psycopg.OperationalError):
        status, message = 503, "База данных недоступна"
    else:
        status, message = 500, "Ошибка базы данных"
    return JSONResponse(status_code=status, content={"detail": message, "sqlstate": state})
