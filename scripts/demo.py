"""Три демонстрационных сценария через работающий HTTP API."""

import argparse
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx


def demonstrate(client):
    def post(path, body=None):
        response = client.post(path, json=body)
        response.raise_for_status()
        return response.json()

    today = datetime.now(ZoneInfo('Europe/Moscow')).date()
    departure = today + timedelta(days=2)
    marker = uuid4().hex[:8]
    hotel = post('/hotels', dict(name=f'Демонстрация {marker}', city='Казань', street='Учебная',
                                 house_number='1', phone='+70000000000'))['id']
    category = post('/categories', dict(hotel_id=hotel, name='Стандарт', capacity=2))['id']
    room = post('/rooms', dict(category_id=category, room_number='205', floor=2))['id']
    guest = post('/guests', dict(full_name='Учебный гость', email=f'{marker}@example.test'))['id']
    post('/tariffs', dict(category_id=category, valid_from=today.isoformat(),
                          valid_to=(today + timedelta(days=365)).isoformat(), price_per_night='3000.00'))
    service = post('/services', dict(hotel_id=hotel, name='Завтрак', price='500.00'))['id']
    body = dict(hotel_id=hotel, guest_id=guest, rooms=[dict(
        room_id=room, planned_in=today.isoformat(), planned_out=departure.isoformat(), guest_ids=[guest],
    )])

    available = client.get('/available-rooms', params=dict(hotel_id=hotel, start=today.isoformat(), end=departure.isoformat()))
    available.raise_for_status()
    assert [row['room_id'] for row in available.json()] == [room]
    first = post('/bookings', body)['id']
    conflict = client.post('/bookings', json=body)
    assert conflict.status_code == 409, conflict.text
    print(f'1. Подбор и бронь {first}. Вторая бронь на те же даты отклонена с HTTP 409.')

    post(f'/bookings/{first}/cancel')
    second = post('/bookings', body)['id']
    print(f'2. Бронь {first} отменена. Освободившийся период снова забронирован, бронь {second}.')

    post(f'/bookings/{second}/payments', dict(amount='3000.00', method='card'))
    post(f'/bookings/{second}/check-in')
    post(f'/bookings/{second}/services', dict(service_id=service, quantity=2))
    error = client.post(f'/bookings/{second}/check-out')
    assert error.status_code == 409, error.text
    response = client.get(f'/bookings/{second}')
    response.raise_for_status()
    card = response.json()
    assert card['rooms'][0]['actual_out'] is None
    assert Decimal(str(card['balance']['amount_due'])) == 4000
    post(f'/bookings/{second}/payments', dict(amount='4000.00', method='card'))
    card = post(f'/bookings/{second}/check-out')
    assert card['status'] == 'completed' and Decimal(str(card['balance']['amount_due'])) == 0
    print('3. Предоплата 3000 руб., заселение, два завтрака, доплата 4000 руб. и выезд. Долг 0 руб.')
    post('/reports/refresh')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8000')
    args = parser.parse_args()
    with httpx.Client(base_url=args.url, timeout=15) as client:
        demonstrate(client)


if __name__ == '__main__':
    main()
