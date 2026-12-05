from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Path, Query
from psycopg import sql

from app import models
from app.db import Database

Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=models.MAX_INTEGER)]
PathId = Annotated[int, Path(gt=0, le=models.MAX_BIGINT)]
OptionalQueryId = Annotated[int | None, Query(gt=0, le=models.MAX_BIGINT)]
SortOrder = Literal["asc", "desc"]


def get_row(connection, table, row_id):
    statement = sql.SQL("SELECT * FROM {} WHERE id = %s").format(sql.Identifier(table))
    row = connection.execute(statement, (row_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Запись не найдена")
    return row


def add_catalog(app, path, table, model, search_column=None, parent_column=None):
    # Имена таблиц и колонок берутся из описания каталога в коде.
    # Значения пользователя передаются параметрами %s.
    table_name = sql.Identifier(table)
    columns = tuple(model.model_fields)

    def list_rows(
        connection: Database,
        q: Annotated[str, Query(max_length=250)] | None = None,
        parent_id: OptionalQueryId = None,
        limit: Limit = 20,
        offset: Offset = 0,
        order: SortOrder = "asc",
    ):
        conditions = [sql.SQL("TRUE")]
        values = []
        if q:
            if search_column is None:
                raise HTTPException(422, "Для этого каталога нет текстового фильтра")
            conditions.append(sql.SQL("{} ILIKE %s").format(sql.Identifier(search_column)))
            values.append(f"%{q}%")
        if parent_id is not None:
            if parent_column is None:
                raise HTTPException(422, "Для этого каталога нет родительского идентификатора")
            conditions.append(sql.SQL("{} = %s").format(sql.Identifier(parent_column)))
            values.append(parent_id)
        direction = sql.SQL("DESC" if order == "desc" else "ASC")
        statement = sql.SQL("SELECT * FROM {} WHERE {} ORDER BY id {} LIMIT %s OFFSET %s").format(
            table_name, sql.SQL(" AND ").join(conditions), direction,
        )
        return connection.execute(statement, (*values, limit, offset)).fetchall()

    def read_row(row_id: PathId, connection: Database):
        return get_row(connection, table, row_id)

    def insert_row(body: model, connection: Database):
        statement = sql.SQL("INSERT INTO {} ({}) VALUES ({}) RETURNING *").format(
            table_name,
            sql.SQL(", ").join(map(sql.Identifier, columns)),
            sql.SQL(", ").join(sql.Placeholder() for _ in columns),
        )
        values = tuple(getattr(body, column) for column in columns)
        return connection.execute(statement, values).fetchone()

    def update_row(row_id: PathId, body: model, connection: Database):
        assignments = (sql.SQL("{} = %s").format(sql.Identifier(column)) for column in columns)
        statement = sql.SQL("UPDATE {} SET {} WHERE id = %s RETURNING *").format(
            table_name, sql.SQL(", ").join(assignments),
        )
        values = tuple(getattr(body, column) for column in columns)
        row = connection.execute(statement, (*values, row_id)).fetchone()
        if row is None:
            raise HTTPException(404, "Запись не найдена")
        return row

    def delete_row(row_id: PathId, connection: Database):
        statement = sql.SQL("DELETE FROM {} WHERE id = %s RETURNING id").format(table_name)
        row = connection.execute(statement, (row_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Запись не найдена")
        return row

    collection = f"/{path}"
    item = f"{collection}/{{row_id}}"
    for route, handler, method, status, description in (
        (collection, list_rows, "GET", 200, "Список с фильтрами и пагинацией"),
        (item, read_row, "GET", 200, "Получить запись"),
        (collection, insert_row, "POST", 201, "Добавить запись"),
        (item, update_row, "PUT", 200, "Заменить поля записи"),
        (item, delete_row, "DELETE", 200, "Удалить запись"),
    ):
        app.add_api_route(
            route, handler, methods=[method], status_code=status, tags=[path],
            name=f"{handler.__name__}_{path}", summary=description,
        )


def register_catalogs(app: FastAPI) -> None:
    catalogs = (
        ("hotels", "hotel", models.Hotel, "name", None),
        ("categories", "room_category", models.Category, "name", "hotel_id"),
        ("rooms", "room", models.Room, "room_number", "category_id"),
        ("tariffs", "tariff", models.Tariff, None, "category_id"),
        ("guests", "guest", models.Guest, "full_name", None),
        ("services", "service", models.Service, "name", "hotel_id"),
    )
    for catalog in catalogs:
        add_catalog(app, *catalog)
