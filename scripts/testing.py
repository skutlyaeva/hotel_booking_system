"""Изолированная база для тестов и измерений."""

import os
from contextlib import contextmanager
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row


@contextmanager
def temporary_database(prefix):
    admin = os.environ.get('ADMIN_DATABASE_URL', '')
    configuration = {key: value for key, value in conninfo_to_dict(admin).items() if key != 'dbname'}
    name = f'{prefix}_{uuid4().hex[:12]}'
    dsn = make_conninfo(**configuration, dbname=name)
    with psycopg.connect(admin, autocommit=True) as control:
        control.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
        try:
            with psycopg.connect(dsn, row_factory=dict_row) as connection:
                connection.execute("SET TIME ZONE 'Europe/Moscow'")
                yield connection, dsn
        finally:
            control.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(name)))
