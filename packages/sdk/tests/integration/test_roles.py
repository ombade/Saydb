"""The database roles are the real safety boundary, so check them without any of our own code."""

import os
from collections.abc import Iterator
from pathlib import Path

import psycopg
import psycopg.sql
import pymysql
import pytest
from dotenv import load_dotenv

pytestmark = pytest.mark.integration

load_dotenv(Path(__file__).parents[4] / ".env")

MYSQL_TABLE_ACCESS_DENIED = 1142


def connect_postgres(role: str) -> psycopg.Connection:
    return psycopg.connect(
        host="127.0.0.1",
        port=int(os.environ.get("DBSAY_PAGILA_PORT", "55432")),
        dbname="pagila",
        user=f"dbsay_{role}",
        password=os.environ[f"DBSAY_{role.upper()}_PASSWORD"],
    )


def connect_mysql(role: str) -> pymysql.Connection:
    return pymysql.connect(
        host="127.0.0.1",
        port=int(os.environ.get("DBSAY_SAKILA_PORT", "53306")),
        database="sandbox",
        user=f"dbsay_{role}",
        password=os.environ[f"DBSAY_{role.upper()}_PASSWORD"],
    )


@pytest.fixture
def pg_read() -> Iterator[psycopg.Connection]:
    with connect_postgres("read") as connection:
        yield connection
        connection.rollback()


@pytest.fixture
def pg_write() -> Iterator[psycopg.Connection]:
    with connect_postgres("write") as connection:
        yield connection
        connection.rollback()


@pytest.fixture
def mysql_read() -> Iterator[pymysql.Connection]:
    with connect_mysql("read") as connection:
        yield connection


@pytest.fixture
def mysql_write() -> Iterator[pymysql.Connection]:
    with connect_mysql("write") as connection:
        yield connection
        connection.rollback()


@pytest.mark.parametrize("schema", ["public", "sandbox"])
def test_postgres_read_role_can_select(pg_read: psycopg.Connection, schema: str):
    query = psycopg.sql.SQL("select count(*) from {}.rental").format(psycopg.sql.Identifier(schema))
    row = pg_read.execute(query).fetchone()
    assert row == (16044,)


@pytest.mark.parametrize(
    "statement",
    [
        "delete from rental where false",
        "delete from sandbox.rental where false",
        "update customer set active = 0 where false",
        "insert into category (name) values ('x')",
        "truncate payment",
        "create table public.x (id int)",
        "create temp table x (id int)",
        "select pg_read_file('/etc/hosts')",
        "copy rental to program 'true'",
        "select nextval('public.customer_customer_id_seq')",
        "select * from rewards_report(1, 1)",  # SECURITY DEFINER, would run as the owner
    ],
)
def test_postgres_read_role_is_refused(pg_read: psycopg.Connection, statement: str):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        pg_read.execute(statement)


def test_postgres_write_role_changes_the_sandbox_only(pg_write: psycopg.Connection):
    deleted = pg_write.execute("delete from sandbox.payment where rental_id = 1")
    assert deleted.rowcount == 1
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        pg_write.execute("delete from public.payment where false")


def test_postgres_write_role_can_insert_with_generated_ids(pg_write: psycopg.Connection):
    row = pg_write.execute(
        "insert into sandbox.rental (rental_date, inventory_id, customer_id, staff_id)"
        " values (now(), 1, 1, 1) returning rental_id"
    ).fetchone()
    assert row is not None
    assert row[0] > 16049


@pytest.mark.parametrize("database", ["sakila", "sandbox"])
def test_mysql_read_role_can_select(mysql_read: pymysql.Connection, database: str):
    mysql_read.select_db(database)
    with mysql_read.cursor() as cursor:
        cursor.execute("select count(*) from rental")
        assert cursor.fetchone() == (16044,)


@pytest.mark.parametrize(
    "statement",
    [
        "delete from sakila.rental where false",
        "delete from sandbox.rental where false",
        "update sakila.customer set active = 0 where false",
        "insert into sakila.category (name) values ('x')",
        "truncate sakila.payment",
        "create table sakila.x (id int)",
    ],
)
def test_mysql_read_role_is_refused(mysql_read: pymysql.Connection, statement: str):
    with mysql_read.cursor() as cursor, pytest.raises(pymysql.err.OperationalError) as caught:
        cursor.execute(statement)
    assert caught.value.args[0] == MYSQL_TABLE_ACCESS_DENIED


def test_mysql_read_role_cannot_read_server_files(mysql_read: pymysql.Connection):
    # MySQL answers NULL instead of an error when the FILE privilege is missing.
    with mysql_read.cursor() as cursor:
        cursor.execute("select load_file('/etc/hosts')")
        assert cursor.fetchone() == (None,)


def test_mysql_write_role_changes_the_sandbox_only(mysql_write: pymysql.Connection):
    with mysql_write.cursor() as cursor:
        assert cursor.execute("delete from sandbox.payment where rental_id = 1") == 1
        with pytest.raises(pymysql.err.OperationalError) as caught:
            cursor.execute("delete from sakila.payment where false")
    assert caught.value.args[0] == MYSQL_TABLE_ACCESS_DENIED
