"""Запуск интеграционных тестов в изолированной базе PostgreSQL."""

import os
import sys
import unittest

from psycopg.conninfo import conninfo_to_dict, make_conninfo

from scripts.manage import grant_app, migrate
from scripts.testing import temporary_database


def main():
    with temporary_database('hotel_test') as (connection, admin_dsn):
        migrate(connection, through='001_schema.sql')
        hotel = connection.execute("""INSERT INTO hotel(name,city,street,house_number,phone)
            VALUES ('Контроль миграции','Тула','Учебная','1','0') RETURNING id""").fetchone()['id']
        guest = connection.execute("""INSERT INTO guest(full_name,phone)
            VALUES ('Контроль миграции','+70000000000') RETURNING id""").fetchone()['id']
        booking = connection.execute("""INSERT INTO booking(hotel_id,guest_id,created_at)
            VALUES (%s,%s,'2020-01-01 09:00:00+03') RETURNING id""", (hotel, guest)).fetchone()['id']
        original = connection.execute("""INSERT INTO payment(booking_id,amount,method,status,paid_at)
            VALUES (%s,500,'cash','posted','2020-01-02 09:00:00+03') RETURNING *""", (booking,)).fetchone()
        connection.commit()
        migrate(connection)
        saved = connection.execute('SELECT * FROM payment WHERE id = %s', (original['id'],)).fetchone()
        if (saved is None or any(saved[field] != value for field, value in original.items())
                or saved['created_at'] != original['paid_at']):
            raise RuntimeError('Миграция должна сохранять платёж и заполнить дату создания')
        print('Старый платёж сохранён, created_at заполнен исторической датой оплаты', flush=True)
        grant_app(connection)
        connection.commit()

        app_config = conninfo_to_dict(admin_dsn)
        app_config.update(user='hotel_app', password=os.environ['APP_DB_PASSWORD'])
        os.environ['ADMIN_DATABASE_URL'] = admin_dsn
        os.environ['DATABASE_URL'] = make_conninfo(**app_config)
        suite = unittest.defaultTestLoader.discover(os.path.dirname(__file__), pattern='test_*.py')
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        print(f'Проверок выполнено: {result.testsRun}', flush=True)
        return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
