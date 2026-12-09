import os
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from queue import Queue
from time import monotonic, sleep
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from scripts.import_guests import import_guests
from scripts.manage import connect_admin


def open_app():
    connection = psycopg.connect(os.environ['DATABASE_URL'], row_factory=dict_row)
    connection.execute("SET TIME ZONE 'Europe/Moscow'")
    return connection


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        with connect_admin() as connection:
            self.today = connection.execute('SELECT CURRENT_DATE AS today').fetchone()['today']
            self.hotel = connection.execute(
                """INSERT INTO hotel(name, city, street, house_number, phone)
                   VALUES ('Контроль SQL','Тула','Учебная','1','0') RETURNING id""",
            ).fetchone()['id']
            self.category = connection.execute(
                "INSERT INTO room_category(hotel_id,name,capacity) VALUES (%s,'Стандарт',2) RETURNING id",
                (self.hotel,),
            ).fetchone()['id']
            self.rooms = [connection.execute(
                'INSERT INTO room(category_id,room_number,floor) VALUES (%s,%s,1) RETURNING id',
                (self.category, str(number)),
            ).fetchone()['id'] for number in (101, 102)]
            connection.execute(
                '''INSERT INTO tariff(category_id,valid_from,valid_to,price_per_night)
                   VALUES (%s,%s,%s,1000),(%s,%s,%s,1500)''',
                (self.category, self.today - timedelta(days=1), self.today + timedelta(days=1),
                 self.category, self.today + timedelta(days=1), self.today + timedelta(days=30)),
            )
            self.guests = [connection.execute(
                'INSERT INTO guest(full_name,email) VALUES (%s,%s) RETURNING id',
                (f'Тестовый гость {index}', f'{uuid4().hex}@example.test'),
            ).fetchone()['id'] for index in range(3)]

    def position(self, *, room=None, guests=None, start=None, end=None):
        return {'room_id': room or self.rooms[0],
                'planned_in': (start or self.today).isoformat(),
                'planned_out': (end or self.today + timedelta(days=2)).isoformat(),
                'guest_ids': guests if guests is not None else self.guests[:1]}

    def reserve(self, connection, positions=None):
        return connection.execute('SELECT create_booking(%s,%s,%s) AS id',
                                  (self.hotel, self.guests[0], Jsonb(positions or [self.position()]))).fetchone()['id']

    def count_bookings(self, connection):
        return connection.execute('SELECT count(*) AS n FROM booking WHERE hotel_id=%s', (self.hotel,)).fetchone()['n']

    def test_price_across_two_tariffs_and_snapshot(self):
        with open_app() as connection:
            booking = self.reserve(connection)
            agreed = connection.execute('SELECT agreed_price FROM booking_room WHERE booking_id=%s', (booking,)).fetchone()['agreed_price']
            self.assertEqual(agreed, 2500)
            connection.execute('UPDATE tariff SET price_per_night=2000 WHERE category_id=%s', (self.category,))
            price = connection.execute('SELECT agreed_price FROM booking_room WHERE booking_id=%s', (booking,)).fetchone()['agreed_price']
            self.assertEqual(price, agreed)

    def test_room_name_unique_inside_hotel(self):
        with open_app() as connection:
            different = connection.execute(
                "INSERT INTO room_category(hotel_id,name,capacity) VALUES (%s,'Люкс',4) RETURNING id",
                (self.hotel,),
            ).fetchone()['id']
            with self.assertRaises(psycopg.Error), connection.transaction():
                connection.execute("INSERT INTO room(category_id,room_number,floor) VALUES (%s,'101',1)", (different,))

    def test_capacity_rejection_rolls_back_first_room(self):
        with self.assertRaises(psycopg.Error):
            with open_app() as connection:
                self.reserve(connection, [self.position(), self.position(room=self.rooms[1], guests=self.guests)])
        with open_app() as connection:
            self.assertEqual(self.count_bookings(connection), 0)

    def test_booking_audit_rolls_back_on_invalid_second_room(self):
        with connect_admin() as connection:
            before = connection.execute('SELECT count(*) AS n FROM audit_log').fetchone()['n']
        with self.assertRaises(psycopg.Error):
            with open_app() as connection:
                self.reserve(connection, [self.position(), self.position(room=self.rooms[1], guests=[99999999])])
        with connect_admin() as connection:
            self.assertEqual(self.count_bookings(connection), 0)
            self.assertEqual(connection.execute('SELECT count(*) AS n FROM audit_log').fetchone()['n'], before)

    def test_check_out_without_payment_has_no_partial_change(self):
        with open_app() as connection:
            booking = self.reserve(connection)
            connection.execute('SELECT booking_check_in(%s)', (booking,))
        with self.assertRaises(psycopg.Error):
            with open_app() as connection:
                connection.execute('SELECT booking_check_out(%s)', (booking,))
        with open_app() as connection:
            row = connection.execute('''SELECT status, actual_out FROM booking b JOIN booking_room br ON b.id=br.booking_id
                                        WHERE b.id=%s''', (booking,)).fetchone()
            self.assertEqual(row, {'status': 'checked_in', 'actual_out': None})
            connection.execute("SELECT booking_record_payment(%s,2500,'card')", (booking,))
            connection.execute('SELECT booking_check_out(%s)', (booking,))
        with connect_admin() as connection:
            self.assertEqual(connection.execute('SELECT status FROM booking WHERE id=%s', (booking,)).fetchone()['status'], 'completed')
            subjects = {row['table_name'] for row in connection.execute('SELECT DISTINCT table_name FROM audit_log')}
            self.assertTrue({'booking', 'payment'} <= subjects)

    def test_role_cannot_bypass_reservation_function_or_change_schema(self):
        statements = [
            ('INSERT INTO booking(hotel_id,guest_id) VALUES (%s,%s)', (self.hotel, self.guests[0])),
            ('CREATE TABLE public.app_cannot_create(id int)', ()),
            ('DELETE FROM audit_log', ()),
        ]
        for statement, values in statements:
            with self.subTest(statement=statement):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    with open_app() as connection:
                        connection.execute(statement, values)

    def test_guest_batch_keeps_valid_rows_and_catches_duplicates(self):
        email = f'{uuid4().hex}@example.test'
        good = {'full_name': 'Импорт', 'phone': '', 'email': email}
        malformed = {'full_name': 'Ошибка', 'phone': '', 'email': 'без адреса'}
        with open_app() as connection:
            result = import_guests(connection, [good, malformed, good])
            self.assertEqual(result['inserted'], 1)
            self.assertEqual([error['line'] for error in result['errors']], [3, 4])
            self.assertEqual(result['errors'][1]['sqlstate'], '23505')

    def test_competing_booking_waits_and_loses_the_same_room(self):
        second_pid = Queue()

        def reserve_while_locked():
            try:
                with open_app() as connection:
                    second_pid.put(connection.info.backend_pid)
                    self.reserve(connection)
                return 'committed'
            except psycopg.Error as error:
                return error.sqlstate

        with ThreadPoolExecutor(max_workers=1) as pool, open_app() as first:
            self.reserve(first)
            future = pool.submit(reserve_while_locked)
            pid = second_pid.get(timeout=5)
            self.assertNotEqual(first.info.backend_pid, pid)
            waited = False
            deadline = monotonic() + 3
            try:
                with connect_admin() as observer:
                    while monotonic() < deadline:
                        row = observer.execute('SELECT %s = ANY(pg_blocking_pids(%s)) AS waiting',
                                               (first.info.backend_pid, pid)).fetchone()
                        if row['waiting']:
                            waited = True
                            break
                        sleep(0.02)
            finally:
                first.commit()
            outcome = future.result(timeout=10)
        self.assertTrue(waited, 'второе подключение должно ждать блокировку первого')
        self.assertIn(outcome, ('P0001', '23514'))
        with open_app() as connection:
            self.assertEqual(self.count_bookings(connection), 1)
        print(f'Защищённый сценарий: второе подключение ждало и получило {outcome}', flush=True)

    def test_unprotected_read_then_insert_reproduces_double_reservation(self):
        # Эта таблица создаётся только во временной тестовой базе.
        with connect_admin() as connection:
            connection.execute('CREATE TABLE reservation_anomaly(room_id bigint, planned_in date, planned_out date)')
        barrier = threading.Barrier(2)

        def reserve_without_lock():
            with connect_admin() as connection:
                available = connection.execute('''SELECT NOT EXISTS (
                    SELECT 1 FROM reservation_anomaly WHERE room_id=1
                    AND planned_in < CURRENT_DATE+2 AND CURRENT_DATE < planned_out) AS available''').fetchone()['available']
                barrier.wait(timeout=5)
                if available:
                    connection.execute('INSERT INTO reservation_anomaly VALUES (1,CURRENT_DATE,CURRENT_DATE+2)')

        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(lambda _: reserve_without_lock(), range(2)))
            with connect_admin() as connection:
                self.assertEqual(connection.execute('SELECT count(*) AS n FROM reservation_anomaly').fetchone()['n'], 2)
            print('Демонстрация аномалии: без блокировки подтверждены две пересекающиеся записи', flush=True)
        finally:
            with connect_admin() as connection:
                connection.execute('DROP TABLE reservation_anomaly')
