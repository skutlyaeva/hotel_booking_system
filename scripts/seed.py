"""Воспроизводимый набор учебных данных с предоплатами и историей проживания."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

DEMO_VERSION = 'seed/demo_v1'
MOSCOW = ZoneInfo('Europe/Moscow')
FIRST_CHECK_IN = date(2026, 11, 20)
DEMO_DAY = date(2026, 12, 15)


def moment(day, hour):
    return datetime.combine(day, time(hour), tzinfo=MOSCOW)


def create_catalogs(connection):
    room_ids, service_ids = [], {}
    for hotel_name, city in [('Волна', 'Казань'), ('Сосны', 'Тула')]:
        hotel = connection.execute(
            """INSERT INTO hotel(name, city, street, house_number, phone)
               VALUES (%s, %s, 'Учебная', '10А', '+70000000000') RETURNING id""",
            (hotel_name, city),
        ).fetchone()['id']
        for index, (category, capacity, price) in enumerate([('Стандарт', 2, 3000), ('Семейный', 4, 5000)], 2):
            category_id = connection.execute(
                'INSERT INTO room_category(hotel_id, name, capacity) VALUES (%s, %s, %s) RETURNING id',
                (hotel, category, capacity),
            ).fetchone()['id']
            connection.execute(
                """INSERT INTO tariff(category_id, valid_from, valid_to, price_per_night)
                   VALUES (%s, '2025-01-01', '2026-12-01', %s), (%s, '2026-12-01', '2035-01-01', %s)""",
                (category_id, price, category_id, price + 500),
            )
            for room_no in range(1, 10):
                room = connection.execute(
                    'INSERT INTO room(category_id, room_number, floor) VALUES (%s, %s, %s) RETURNING id',
                    (category_id, f'{index}{room_no:02d}', index),
                ).fetchone()['id']
                room_ids.append((room, hotel))
        service_ids[hotel] = connection.execute(
            "INSERT INTO service(hotel_id, name, price) VALUES (%s, 'Завтрак', 600) RETURNING id", (hotel,),
        ).fetchone()['id']
        connection.execute("INSERT INTO service(hotel_id, name, price) VALUES (%s, 'Парковка', 400)", (hotel,))
    names = ('Анна Иванова', 'Иван Орлов', 'Мария Попова', 'Дмитрий Соколов', 'Елена Смирнова')
    guests = []
    for index in range(120):
        guest = connection.execute(
            'INSERT INTO guest(full_name, phone, email) VALUES (%s, %s, %s) RETURNING id',
            (names[index % len(names)], f'+7000{index:07d}', f'hotel-demo-{index}@example.test'),
        ).fetchone()['id']
        guests.append(guest)
    return room_ids, service_ids, guests


def insert_payment(connection, booking_id, amount, paid_at=None, status='posted'):
    connection.execute(
        """INSERT INTO payment(booking_id, amount, method, status, paid_at)
           VALUES (%s, %s, 'card', %s, %s)""", (booking_id, amount, status, paid_at),
    )


def create_demo_booking(connection, index, room, hotel, guest, service, arrival):
    departure = arrival + timedelta(days=2 + index % 2)
    check_in = moment(arrival, 14)
    booking = connection.execute(
        'INSERT INTO booking(hotel_id, guest_id, created_at) VALUES (%s, %s, %s) RETURNING id',
        (hotel, guest, check_in - timedelta(days=10)),
    ).fetchone()['id']
    position = connection.execute(
        '''INSERT INTO booking_room(booking_id, room_id, planned_in, planned_out, agreed_price)
           VALUES (%s, %s, %s, %s, 0) RETURNING id, agreed_price''', (booking, room, arrival, departure),
    ).fetchone()
    position_id = position['id']
    connection.execute('INSERT INTO room_guest VALUES (%s, %s)', (position_id, guest))
    if index % 11 == 0:
        connection.execute("UPDATE booking SET status = 'cancelled' WHERE id = %s", (booking,))
        return

    total = position['agreed_price']
    if index % 3 == 0:
        unit_price = connection.execute(
            '''INSERT INTO service_order(booking_id, service_id, quantity, unit_price, ordered_at)
               VALUES (%s, %s, 2, 0, %s) RETURNING unit_price''', (booking, service, check_in),
        ).fetchone()['unit_price']
        total += 2 * unit_price
    if index % 13 == 0:
        insert_payment(connection, booking, 100, status='failed')
    if arrival <= DEMO_DAY:
        insert_payment(connection, booking, total / 2, check_in - timedelta(days=5))
        connection.execute('UPDATE booking_room SET actual_in = %s WHERE id = %s', (check_in, position_id))
        connection.execute("UPDATE booking SET status = 'checked_in' WHERE id = %s", (booking,))
        if departure <= DEMO_DAY:
            check_out = moment(departure, 12)
            insert_payment(connection, booking, total / 2, check_out)
            connection.execute('UPDATE booking_room SET actual_out = %s WHERE id = %s', (check_out, position_id))
            connection.execute("UPDATE booking SET status = 'completed' WHERE id = %s", (booking,))
    elif index % 5 == 0:
        insert_payment(connection, booking, 1000, status='pending')


def seed(connection):
    connection.execute('LOCK TABLE schema_migration IN EXCLUSIVE MODE')
    if connection.execute('SELECT 1 FROM schema_migration WHERE name = %s', (DEMO_VERSION,)).fetchone():
        print('Начальное наполнение уже выполнено')
        return
    rooms, services, guests = create_catalogs(connection)
    for period in range(12):
        arrival = FIRST_CHECK_IN + timedelta(days=5 * period)
        for offset, (room, hotel) in enumerate(rooms):
            index = period * len(rooms) + offset
            create_demo_booking(connection, index, room, hotel, guests[index % len(guests)], services[hotel], arrival)
    connection.execute('SELECT refresh_receipts()')
    connection.execute('INSERT INTO schema_migration(name) VALUES (%s)', (DEMO_VERSION,))
    print(f'Наполнение завершено: 2 гостиницы, {len(rooms)} номеров, {len(guests)} гостей и {12 * len(rooms)} броней')
