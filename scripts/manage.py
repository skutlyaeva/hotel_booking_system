"""Подготовка схемы, отдельной роли приложения и учебных данных."""

import argparse
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATALOGS = ('hotel', 'room_category', 'room', 'tariff', 'guest', 'service')
OPERATIONS = ('booking', 'booking_room', 'room_guest', 'payment', 'service_order')
VIEWS = ('v_booking_details', 'v_booking_balance', 'mv_daily_receipts')
API_FUNCTIONS = (
    'lock_hotel(bigint)',  # Его вызывают триггеры редактирования справочников.
    'create_booking(bigint, bigint, jsonb)',
    'booking_cancel(bigint)', 'booking_delete(bigint)', 'booking_check_in(bigint)', 'booking_check_out(bigint)',
    'booking_add_service(bigint, bigint, integer)',
    'booking_record_payment(bigint, numeric, text)', 'refresh_receipts()',
)
BASE_COLUMNS = {
    'hotel': {'id', 'name', 'city', 'street', 'house_number', 'phone'},
    'room_category': {'id', 'hotel_id', 'name', 'capacity'},
    'room': {'id', 'category_id', 'room_number', 'floor'},
    'tariff': {'id', 'category_id', 'valid_from', 'valid_to', 'price_per_night'},
    'guest': {'id', 'full_name', 'phone', 'email'},
    'booking': {'id', 'hotel_id', 'guest_id', 'created_at', 'status'},
    'booking_room': {'id', 'booking_id', 'room_id', 'planned_in', 'planned_out',
                     'agreed_price', 'actual_in', 'actual_out'},
    'room_guest': {'booking_room_id', 'guest_id'},
    'payment': {'id', 'booking_id', 'amount', 'method', 'status', 'paid_at'},
    'service': {'id', 'hotel_id', 'name', 'price'},
    'service_order': {'id', 'booking_id', 'service_id', 'quantity', 'unit_price', 'ordered_at'},
}


def init_env(path=ROOT / '.env'):
    existing = path.read_text() if path.exists() else ''
    keys = ('POSTGRES_PASSWORD', 'APP_DB_PASSWORD')
    lines = existing.splitlines()
    missing = set(keys)
    for index, line in enumerate(lines):
        name, _, value = line.partition('=')
        name = name.strip()
        if name in missing:
            missing.remove(name)
            if not value.strip():
                lines[index] = f'{name}={secrets.token_hex(24)}'
    lines.extend(f'{name}={secrets.token_hex(24)}' for name in keys if name in missing)
    result = '\n'.join(lines) + '\n'
    if result != existing:
        descriptor = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, 'w') as stream:
            stream.write(result)
    path.chmod(0o600)
    print('Настройки .env готовы. Действующие пароли сохранены.')


def connect_admin():
    import psycopg
    from psycopg.rows import dict_row

    connection = psycopg.connect(os.environ.get('ADMIN_DATABASE_URL', ''), row_factory=dict_row)
    connection.execute("SET TIME ZONE 'Europe/Moscow'")
    return connection


def adopt_saved_schema(connection):
    columns = {name: set() for name in BASE_COLUMNS}
    for row in connection.execute("""SELECT table_name, column_name FROM information_schema.columns
                                    WHERE table_schema = 'public' AND table_name = ANY(%s)""",
                                  (list(BASE_COLUMNS),)):
        columns[row['table_name']].add(row['column_name'])
    if not any(columns.values()):
        return False
    mismatches = [name for name in columns if columns[name] != BASE_COLUMNS[name]]
    if mismatches:
        raise RuntimeError('Схема из DBeaver отличается от schema.sql в таблицах: ' + ', '.join(mismatches))
    print('Принята существующая схема из DBeaver. Её таблицы и строки сохранены.')
    return True


def migrate(connection, *, through=None, adopt=False):
    connection.execute('''CREATE TABLE IF NOT EXISTS schema_migration (
        name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())''')
    connection.execute('LOCK TABLE schema_migration IN EXCLUSIVE MODE')
    applied = {row['name'] for row in connection.execute('SELECT name FROM schema_migration')}
    files = [ROOT / 'sql' / 'schema.sql', *sorted((ROOT / 'sql' / 'migrations').glob('*.sql'))]
    for path in files:
        name = '001_schema.sql' if path.name == 'schema.sql' else path.name
        if through is not None and name > through:
            break
        if name in applied:
            continue
        already_created = name == '001_schema.sql' and adopt and adopt_saved_schema(connection)
        if not already_created:
            connection.execute(path.read_text(encoding='utf-8'), prepare=False)
        connection.execute('INSERT INTO schema_migration(name) VALUES (%s)', (name,))
        print(f'Миграция {name}')


def grant_app(connection):
    from psycopg import sql

    password = os.environ.get('APP_DB_PASSWORD')
    if not password:
        raise RuntimeError('Задайте APP_DB_PASSWORD через окружение')
    if not connection.execute("SELECT 1 FROM pg_roles WHERE rolname = 'hotel_app'").fetchone():
        connection.execute('CREATE ROLE hotel_app LOGIN')
    connection.execute(sql.SQL('ALTER ROLE hotel_app PASSWORD {}').format(sql.Literal(password)))
    connection.execute('REVOKE CREATE ON SCHEMA public FROM PUBLIC')
    connection.execute('GRANT USAGE ON SCHEMA public TO hotel_app')
    connection.execute('REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC')
    for name in (*CATALOGS, *OPERATIONS, *VIEWS):
        table = sql.Identifier(name)
        connection.execute(sql.SQL('REVOKE ALL ON {} FROM hotel_app').format(table))
        rights = 'SELECT, INSERT, UPDATE, DELETE' if name in CATALOGS else 'SELECT'
        connection.execute(sql.SQL('GRANT {} ON {} TO hotel_app').format(sql.SQL(rights), table))
    for signature in API_FUNCTIONS:
        connection.execute(sql.SQL('GRANT EXECUTE ON FUNCTION public.{} TO hotel_app').format(sql.SQL(signature)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['init-env', 'migrate', 'seed', 'setup'])
    args = parser.parse_args()
    if args.command == 'init-env':
        init_env()
        return
    with connect_admin() as connection:
        if args.command in ('migrate', 'setup'):
            migrate(connection, adopt=True)
            grant_app(connection)
        if args.command in ('seed', 'setup'):
            from scripts.seed import seed
            seed(connection)


if __name__ == '__main__':
    main()
