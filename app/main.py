from datetime import date
from pathlib import Path
from typing import Annotated

import psycopg
from fastapi import FastAPI, HTTPException, Query
from psycopg import sql
from psycopg.types.json import Jsonb

from app import models
from app.catalogs import Limit, Offset, OptionalQueryId, PathId, SortOrder, get_row, register_catalogs
from app.db import Database, database_error

app = FastAPI(title="Бронирование гостиниц", version="1.0.0")
app.add_exception_handler(psycopg.Error, database_error)
register_catalogs(app)

QUERY_FOLDER = Path(__file__).resolve().parents[1] / "sql" / "queries"
REPORTS = (
    ("01_free_rooms.sql", "Свободные номера"),
    ("02_arrivals.sql", "Предстоящие заезды"),
    ("03_booking_balance.sql", "Остаток к оплате"),
    ("04_repeat_customers.sql", "Повторные заказчики"),
    ("05_service_demand.sql", "Спрос на услуги"),
    ("06_customer_booking_history.sql", "История бронирований"),
    ("07_daily_receipts.sql", "Поступления по дням"),
    ("08_hotel_occupancy.sql", "Плановая загрузка"),
)


@app.get("/health", tags=["Система"])
def health(connection: Database):
    connection.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/available-rooms", tags=["Бронирования"], summary="Подобрать номер на даты")
def available_rooms(
    start: date,
    end: date,
    connection: Database,
    hotel_id: OptionalQueryId = None,
    city: Annotated[str | None, Query(min_length=1, max_length=250)] = None,
    capacity: Annotated[int, Query(gt=0, le=models.MAX_INTEGER)] = 1,
    limit: Limit = 20,
    offset: Offset = 0,
):
    if end <= start:
        raise HTTPException(422, "Дата выезда должна быть позже даты заезда")
    # Формула пересечения периодов совпадает с запросом 01_free_rooms.sql.
    return connection.execute(
        """
        SELECT h.id AS hotel_id, h.name AS hotel_name, h.city,
               r.id AS room_id, r.room_number, c.name AS category_name, c.capacity
        FROM room AS r
        JOIN room_category AS c ON c.id = r.category_id
        JOIN hotel AS h ON h.id = c.hotel_id
        WHERE (CAST(%(hotel_id)s AS bigint) IS NULL OR h.id = %(hotel_id)s)
          AND (CAST(%(city)s AS text) IS NULL OR h.city ILIKE %(city)s)
          AND c.capacity >= %(capacity)s
          AND NOT EXISTS (
              SELECT 1 FROM booking_room AS br
              JOIN booking AS b ON b.id = br.booking_id
              WHERE br.room_id = r.id
                AND b.status IN ('confirmed', 'checked_in')
                AND br.planned_in < %(end)s AND br.planned_out > %(start)s
          )
        ORDER BY h.name, r.room_number, r.id
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        dict(start=start, end=end, hotel_id=hotel_id, city=city, capacity=capacity, limit=limit, offset=offset),
    ).fetchall()


def booking_details(connection, booking_id):
    booking = get_row(connection, "booking", booking_id)
    rooms = connection.execute(
        """
        SELECT br.*, r.room_number
        FROM booking_room AS br JOIN room AS r ON r.id = br.room_id
        WHERE br.booking_id = %s ORDER BY br.id
        """,
        (booking_id,),
    ).fetchall()
    occupants = connection.execute(
        """
        SELECT rg.booking_room_id, g.id AS guest_id, g.full_name
        FROM room_guest AS rg JOIN guest AS g ON g.id = rg.guest_id
        JOIN booking_room AS br ON br.id = rg.booking_room_id
        WHERE br.booking_id = %s ORDER BY rg.guest_id
        """,
        (booking_id,),
    ).fetchall()
    for room in rooms:
        room["guests"] = [guest for guest in occupants if guest["booking_room_id"] == room["id"]]
    booking["rooms"] = rooms
    booking["services"] = connection.execute(
        """
        SELECT so.*, s.name AS service_name
        FROM service_order AS so JOIN service AS s ON s.id = so.service_id
        WHERE so.booking_id = %s ORDER BY so.id
        """,
        (booking_id,),
    ).fetchall()
    booking["payments"] = connection.execute(
        "SELECT * FROM payment WHERE booking_id = %s ORDER BY id", (booking_id,)
    ).fetchall()
    booking["balance"] = connection.execute(
        """
        SELECT rooms_total, services_total, total_amount, paid_amount, amount_due
        FROM v_booking_balance WHERE booking_id = %s
        """,
        (booking_id,),
    ).fetchone()
    return booking


@app.get("/bookings", tags=["Бронирования"], summary="Получить список броней")
def list_bookings(
    connection: Database,
    hotel_id: OptionalQueryId = None,
    guest_id: OptionalQueryId = None,
    status: models.BookingStatus | None = None,
    limit: Limit = 20,
    offset: Offset = 0,
    order: SortOrder = "desc",
):
    direction = "DESC" if order == "desc" else "ASC"
    return connection.execute(
        f"""
        SELECT id, hotel_id, guest_id, created_at, status FROM booking
        WHERE (CAST(%(hotel)s AS bigint) IS NULL OR hotel_id = %(hotel)s)
          AND (CAST(%(guest)s AS bigint) IS NULL OR guest_id = %(guest)s)
          AND (CAST(%(status)s AS text) IS NULL OR status = %(status)s)
        ORDER BY id {direction} LIMIT %(limit)s OFFSET %(offset)s
        """,
        dict(hotel=hotel_id, guest=guest_id, status=status, limit=limit, offset=offset),
    ).fetchall()


@app.post("/bookings", status_code=201, tags=["Бронирования"], summary="Создать бронь с номерами и гостями")
def create_booking(body: models.Booking, connection: Database):
    rooms = [room.model_dump(mode="json") for room in body.rooms]
    result = connection.execute(
        "SELECT create_booking(%s, %s, %s) AS id", (body.hotel_id, body.guest_id, Jsonb(rooms)),
    ).fetchone()
    return booking_details(connection, result["id"])


@app.get("/bookings/{booking_id}", tags=["Бронирования"], summary="Открыть карточку брони")
def read_booking(booking_id: PathId, connection: Database):
    # Карточка собирается несколькими SELECT. Они читают один снимок данных.
    connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    return booking_details(connection, booking_id)


@app.delete("/bookings/{booking_id}", tags=["Бронирования"], summary="Удалить отменённую бронь без платежей")
def delete_booking(booking_id: PathId, connection: Database):
    connection.execute("SELECT booking_delete(%s)", (booking_id,))
    return {"id": booking_id}


@app.post("/bookings/{booking_id}/check-in", tags=["Бронирования"], summary="Заселить гостей")
def check_in(booking_id: PathId, connection: Database):
    connection.execute("SELECT booking_check_in(%s)", (booking_id,))
    return booking_details(connection, booking_id)


@app.post("/bookings/{booking_id}/check-out", tags=["Бронирования"], summary="Оформить выезд")
def check_out(booking_id: PathId, connection: Database):
    connection.execute("SELECT booking_check_out(%s)", (booking_id,))
    return booking_details(connection, booking_id)


@app.post("/bookings/{booking_id}/cancel", tags=["Бронирования"], summary="Отменить неоплаченную бронь")
def cancel_booking(booking_id: PathId, connection: Database):
    connection.execute("SELECT booking_cancel(%s)", (booking_id,))
    return booking_details(connection, booking_id)


@app.post("/bookings/{booking_id}/services", status_code=201, tags=["Бронирования"], summary="Заказать услугу")
def add_service(booking_id: PathId, body: models.ServiceOrder, connection: Database):
    result = connection.execute(
        "SELECT booking_add_service(%s, %s, %s) AS id", (booking_id, body.service_id, body.quantity),
    ).fetchone()
    return get_row(connection, "service_order", result["id"])


@app.post("/bookings/{booking_id}/payments", status_code=201, tags=["Бронирования"], summary="Провести платёж")
def record_payment(booking_id: PathId, body: models.Payment, connection: Database):
    result = connection.execute(
        "SELECT booking_record_payment(%s, %s, %s) AS id", (booking_id, body.amount, body.method),
    ).fetchone()
    return get_row(connection, "payment", result["id"])


@app.get("/reports", tags=["Отчёты"], summary="Получить перечень восьми отчётов")
def list_reports():
    return [{"number": number, "name": name} for number, (_, name) in enumerate(REPORTS, start=1)]


@app.get("/reports/{number}", tags=["Отчёты"], summary="Выполнить один из восьми SQL-отчётов")
def read_report(number: int, connection: Database, limit: Limit = 20, offset: Offset = 0):
    if not 1 <= number <= len(REPORTS):
        raise HTTPException(404, "Отчёт не найден")
    filename, _ = REPORTS[number - 1]
    # Путь выбирается по номеру из известного списка, а не из пользовательской строки.
    statement = (QUERY_FOLDER / filename).read_text(encoding="utf-8").rstrip().removesuffix(";")
    pagination = sql.SQL("\nLIMIT {} OFFSET {}").format(sql.Literal(limit), sql.Literal(offset))
    return connection.execute(sql.SQL(statement) + pagination).fetchall()


@app.post("/reports/refresh", tags=["Отчёты"], summary="Обновить материализованный отчёт")
def refresh_report(connection: Database):
    connection.execute("SELECT refresh_receipts()")
    return {"status": "refreshed"}


@app.get("/statistics/daily-receipts", tags=["Отчёты"], summary="Прочитать сохранённые дневные поступления")
def daily_receipts(connection: Database, limit: Limit = 20, offset: Offset = 0):
    return connection.execute(
        "SELECT * FROM mv_daily_receipts ORDER BY receipt_day DESC, hotel_id LIMIT %s OFFSET %s",
        (limit, offset),
    ).fetchall()
