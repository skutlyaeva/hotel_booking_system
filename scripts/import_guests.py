"""Пакетная загрузка карточек гостей из CSV."""

import argparse
import csv
import json
import os
import re

import psycopg

FIELDS = ('full_name', 'phone', 'email')
EMAIL = re.compile(r'[^\s@]+@[^\s@]+\.[^\s@]+')


def import_guests(connection, rows):
    inserted, errors = 0, []
    for line, row in enumerate(rows, start=2):
        if None in row or any(row[field] is None for field in FIELDS):
            errors.append({'line': line, 'message': 'Ожидаются ровно три поля'})
            continue
        name, phone, email = (row[field].strip() for field in FIELDS)
        if not name or not (phone or email) or (email and not EMAIL.fullmatch(email)):
            errors.append({'line': line, 'message': 'Укажите ФИО и контакт, проверьте формат email'})
            continue
        try:
            # Внутри внешней транзакции это SAVEPOINT для одной строки.
            with connection.transaction():
                connection.execute('INSERT INTO guest(full_name, phone, email) VALUES (%s, %s, %s)',
                                   (name, phone or None, email or None))
        except psycopg.IntegrityError as error:
            errors.append({'line': line, 'sqlstate': error.sqlstate, 'message': 'Нарушено ограничение гостя'})
        else:
            inserted += 1
    return {'inserted': inserted, 'errors': errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path')
    args = parser.parse_args()
    with open(args.path, newline='', encoding='utf-8-sig') as source:
        rows = csv.DictReader(source)
        if tuple(rows.fieldnames or ()) != FIELDS:
            parser.error('Первой строкой должны быть заголовки full_name,phone,email')
        with psycopg.connect(os.environ.get('DATABASE_URL', '')) as connection:
            with connection.transaction():
                result = import_guests(connection, rows)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
