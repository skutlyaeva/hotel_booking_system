"""Измерения PostgreSQL на отдельном масштабируемом наборе данных."""

import argparse
import json
import statistics
from datetime import datetime
from pathlib import Path
from time import perf_counter
from zoneinfo import ZoneInfo

from scripts.manage import ROOT, migrate
from scripts.testing import temporary_database

INDEXES = ('booking_guest_created_idx', 'booking_room_dates_idx', 'payment_booking_status_idx')
NUMBERS = '''WITH RECURSIVE numbers(n) AS (
    SELECT 1 UNION ALL SELECT n + 1 FROM numbers WHERE n < %(count)s
)\n'''


def load(connection, count):
    hotel = connection.execute(
        """INSERT INTO hotel(name, city, street, house_number, phone)
           VALUES ('Гостиница стенда','Казань','Учебная','1','0') RETURNING id""",
    ).fetchone()['id']
    category = connection.execute(
        "INSERT INTO room_category(hotel_id,name,capacity) VALUES (%s,'Стандарт',2) RETURNING id", (hotel,),
    ).fetchone()['id']
    connection.execute(
        """INSERT INTO tariff(category_id,valid_from,valid_to,price_per_night)
           VALUES (%s,'2020-01-01','2100-01-01',1000)""", (category,),
    )
    connection.execute(NUMBERS + "INSERT INTO guest(full_name,phone) SELECT 'Гость '||n, '0'||n FROM numbers",
                       {'count': 1000})
    connection.execute(
        NUMBERS + 'INSERT INTO room(category_id,room_number,floor) SELECT %(category)s,n::text,1 FROM numbers',
        {'count': 1000, 'category': category},
    )
    # В новой временной базе ключи начинаются с 1. Повторный заезд
    # в тот же номер через три дня не перекрывает предыдущие две ночи.
    connection.execute(NUMBERS + '''INSERT INTO booking(hotel_id,guest_id,created_at)
        SELECT %(hotel)s, 1 + ((n-1) %% 1000), '2024-01-01'::timestamptz + n * interval '1 minute'
        FROM numbers''', {'count': count, 'hotel': hotel})
    connection.execute('''INSERT INTO booking_room(booking_id,room_id,planned_in,planned_out,agreed_price)
        SELECT id, 1 + ((id-1) % 1000), DATE '2024-01-01' + ((id-1)/1000)::integer * 3,
               DATE '2024-01-03' + ((id-1)/1000)::integer * 3, 0 FROM booking''')
    connection.execute('''INSERT INTO payment(booking_id,amount,method,status,paid_at)
        SELECT id, 1000, 'card', 'posted', created_at FROM booking''')
    connection.commit()
    print(f'Набор стенда: {count} броней, {count} позиций, {count} платежей', flush=True)
    return hotel


def explain(connection, query):
    runs = []
    result = None
    for iteration in range(6):
        result = connection.execute('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' + query).fetchone()['QUERY PLAN'][0]
        if iteration:
            runs.append(result['Execution Time'])
    return {'median_ms': statistics.median(runs), 'runs_ms': runs, 'explain': result}


def measure_inserts(connection, hotel):
    elapsed = []
    for iteration in range(6):
        start = perf_counter()
        with connection.transaction(force_rollback=True):
            booking = connection.execute(
                'INSERT INTO booking(hotel_id,guest_id) VALUES (%s,1) RETURNING id', (hotel,),
            ).fetchone()['id']
            connection.execute(
                """INSERT INTO booking_room(booking_id,room_id,planned_in,planned_out,agreed_price)
                   VALUES (%s,1,'2090-01-01','2090-01-03',0)""", (booking,),
            )
            connection.execute(
                """INSERT INTO payment(booking_id,amount,method,status,paid_at)
                   VALUES (%s,1000,'card','posted',now())""", (booking,),
            )
        if iteration:
            elapsed.append((perf_counter() - start) * 1000)
    return statistics.median(elapsed)


def plan_nodes(plan):
    node = plan['Node Type']
    if 'Index Name' in plan:
        node += f" ({plan['Index Name']})"
    return [node, *(label for child in plan.get('Plans', []) for label in plan_nodes(child))]


def blocks(plan):
    return plan.get('Shared Hit Blocks', 0) + plan.get('Shared Read Blocks', 0)


def write_results(output, result):
    output.mkdir(parents=True, exist_ok=True)
    (output / 'performance.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    lines = ['# Производительность PostgreSQL', '',
             f"Замер {result['measured_at']}. {result['postgres']}.", '',
             f"На отдельном стенде {result['bookings']} броней и {result['operational_rows']} операционных записей. "
             'Для каждого варианта выполнен один прогревочный и пять измерительных запусков. '
             'Сравнивается медиана Execution Time из EXPLAIN (ANALYZE, BUFFERS).', '',
             '| Запрос | До, мс | После, мс | Общие буферы до → после |', '|---|---:|---:|---:|']
    plans = []
    for title, old in result['before'].items():
        new = result['after'][title]
        old_plan, new_plan = old['explain']['Plan'], new['explain']['Plan']
        lines.append(f"| {title} | {old['median_ms']:.3f} | {new['median_ms']:.3f} | {blocks(old_plan)} → {blocks(new_plan)} |")
        plans.append(f"| {title} | {', '.join(plan_nodes(old_plan))} | {', '.join(plan_nodes(new_plan))} |")
    lines.extend(['', '| Запрос | План до | План после |', '|---|---|---|', *plans, '',
                  'Индекс по гостю, времени и ID помогает выбрать последние брони без отдельной сортировки. '
                  'Индекс по номеру и датам уменьшает число позиций, которые надо проверить на пересечение. '
                  'Индекс по брони и статусу сужает поиск проведённых платежей. '
                  'Полные планы с фактическим числом строк и буферами сохранены в performance.json.', '',
                  f"Медиана клиентского времени вставки брони, позиции и платежа с откатом составила "
                  f"{result['insert_before_ms']:.3f} мс до и {result['insert_after_ms']:.3f} мс после. "
                  'Дополнительные индексы требуют места и обновления при записи. '
                  'В этом замере они также ускоряют проверки занятости и баланса в триггерах. '
                  'Измерение отражает всю операцию вместе с этими проверками и откатом.', '',
                  'Базовые индексы ключей и остальные ограничения сохранены в обоих вариантах. '
                  'Параметры планировщика одинаковы. Время зависит от кеша, оборудования и распределения данных.'])
    (output / 'performance.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print('\n'.join(lines[6:12]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bookings', type=int, default=36000)
    parser.add_argument('--output', type=Path, default=ROOT / 'docs')
    args = parser.parse_args()
    if not 1000 <= args.bookings <= 500000:
        parser.error('Количество броней должно быть от 1000 до 500 000')

    queries = {
        'Последние брони гостя': 'SELECT id, created_at, status FROM booking WHERE guest_id=42 ORDER BY created_at DESC, id DESC LIMIT 20',
        'Проверка занятости номера': """SELECT br.id FROM booking_room br JOIN booking b ON b.id=br.booking_id
            WHERE br.room_id=123 AND br.planned_in < DATE '2024-02-04' AND br.planned_out > DATE '2024-02-01'
            AND b.status IN ('confirmed','checked_in')""",
        'Проведённые платежи брони': f"SELECT amount, paid_at FROM payment WHERE booking_id={args.bookings // 2} AND status='posted'",
    }
    with temporary_database('hotel_benchmark') as (connection, _):
        migrate(connection)
        hotel = load(connection, args.bookings)
        index_definitions = connection.execute(
            'SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = %s AND indexname = ANY(%s)',
            ('public', list(INDEXES)),
        ).fetchall()
        if {row['indexname'] for row in index_definitions} != set(INDEXES):
            raise RuntimeError('В миграциях должны быть созданы все три сравниваемых индекса')
        from psycopg import sql
        for index_name in INDEXES:
            connection.execute(sql.SQL('DROP INDEX {}').format(sql.Identifier(index_name)))
        connection.execute('ANALYZE')
        connection.commit()
        before = {name: explain(connection, query) for name, query in queries.items()}
        insert_before = measure_inserts(connection, hotel)
        for index in index_definitions:
            connection.execute(index['indexdef'])
        connection.execute('ANALYZE')
        connection.commit()
        after = {name: explain(connection, query) for name, query in queries.items()}
        insert_after = measure_inserts(connection, hotel)
        result = dict(
            measured_at=datetime.now(ZoneInfo('Europe/Moscow')).isoformat(timespec='seconds'),
            postgres=connection.execute('SELECT version() AS version').fetchone()['version'],
            bookings=args.bookings, operational_rows=args.bookings * 3, before=before, after=after,
            insert_before_ms=insert_before, insert_after_ms=insert_after,
        )
    write_results(args.output, result)


if __name__ == '__main__':
    main()
