"""Connections to the local sample databases. Nothing here is for a real customer database."""

from typing import Literal

import psycopg
import pymysql

from proto.config import Database, Role, Settings

USERS: dict[Role, str] = {"read": "dbsay_read", "write": "dbsay_write", "admin": "postgres"}


def connect_postgres(
    settings: Settings, database: Literal["pagila", "scale"], role: Role = "read"
) -> psycopg.Connection:
    return psycopg.connect(
        host="127.0.0.1",
        port=settings.ports[database],
        dbname=database,
        user=USERS[role],
        password=settings.passwords[role],
        options="-c timezone=UTC",
    )


def connect_mysql(settings: Settings, role: Role = "read") -> pymysql.Connection:
    """Connect to Sakila. The write role starts in the sandbox, the only place it can see."""
    return pymysql.connect(
        host="127.0.0.1",
        port=settings.ports["sakila"],
        database="sandbox" if role == "write" else "sakila",
        user="root" if role == "admin" else USERS[role],
        password=settings.passwords[role],
        init_command="set time_zone = '+00:00'",
    )


def connect(
    settings: Settings, database: Database, role: Role = "read"
) -> psycopg.Connection | pymysql.Connection:
    if database == "sakila":
        return connect_mysql(settings, role)
    return connect_postgres(settings, database, role)


def load_columns(connection: psycopg.Connection, schemas: list[str]) -> list[tuple[str, ...]]:
    """Return (schema, table, column, type) for every column. P1-09 replaces this."""
    return connection.execute(
        "select table_schema, table_name, column_name, data_type"
        " from information_schema.columns where table_schema = any(%s)"
        " order by table_schema, table_name, ordinal_position",
        [schemas],
    ).fetchall()
