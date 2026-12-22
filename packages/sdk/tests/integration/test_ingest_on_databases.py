"""Introspection and sampling against real Pagila, Sakila and the scale schema."""

import json
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pymysql
import pytest
from dbsay.adapters.sql.introspect_mysql import introspect_mysql
from dbsay.adapters.sql.introspect_pg import introspect_postgres
from dbsay.adapters.sql.mysql import MySQLValueReader
from dbsay.adapters.sql.postgres import PostgresValueReader
from dbsay.errors import QueryFailed
from dbsay.ingestion.hashing import structural_hash
from dbsay.ingestion.sampling import profile_columns
from dbsay.models import RawTable, TableRef
from proto.config import load_settings
from proto.db import connect_mysql, connect_postgres

pytestmark = pytest.mark.integration

GROUND_TRUTH = Path(__file__).parents[4] / "infra/sample-data/scale/generated/ground_truth.json"


@pytest.fixture(scope="module")
def pagila() -> Iterator[psycopg.Connection]:
    with connect_postgres(load_settings(), "pagila") as connection:
        yield connection


@pytest.fixture(scope="module")
def sakila() -> Iterator[pymysql.Connection]:
    with connect_mysql(load_settings()) as connection:
        yield connection


@pytest.fixture(scope="module")
def pagila_tables(pagila: psycopg.Connection) -> dict[str, RawTable]:
    return {table.ref.name: table for table in introspect_postgres(pagila, ["public"])}


@pytest.fixture(scope="module")
def sakila_tables(sakila: pymysql.Connection) -> dict[str, RawTable]:
    return {table.ref.name: table for table in introspect_mysql(sakila, ["sakila"])}


def targets(table: RawTable) -> dict[tuple[str, ...], str]:
    return {key.columns: str(key.target) for key in table.foreign_keys}


def test_pagila_tables_keys_and_comments(pagila_tables: dict[str, RawTable]):
    base = {name for name, table in pagila_tables.items() if table.kind == "table"}
    assert len(base) == 15
    assert not any(name.startswith("payment_p") for name in pagila_tables)
    assert all(pagila_tables[name].primary_key for name in base)
    assert pagila_tables["film_actor"].primary_key == ("actor_id", "film_id")
    assert targets(pagila_tables["film"]) == {
        ("language_id",): "public.language",
        ("original_language_id",): "public.language",
    }
    assert pagila_tables["rental"].comment == "One row per disc rented out."
    assert pagila_tables["rental"].row_estimate == 16044
    assert pagila_tables["film_list"].kind == "view"


def test_partition_keys_belong_to_the_partitioned_table(pagila_tables: dict[str, RawTable]):
    assert targets(pagila_tables["payment"]) == {
        ("customer_id",): "public.customer",
        ("rental_id",): "public.rental",
        ("staff_id",): "public.staff",
    }


def test_two_scans_give_the_same_hashes(pagila: psycopg.Connection):
    first, second = (
        [structural_hash(table) for table in introspect_postgres(pagila)] for _ in range(2)
    )
    assert first == second
    assert len(set(first)) == len(first)


def test_pagila_profiles(pagila: psycopg.Connection, pagila_tables: dict[str, RawTable]):
    reader = PostgresValueReader(pagila)
    customer = profile_columns(pagila_tables["customer"], reader)
    flagged = {name for name, profile in customer.items() if profile.pii != "none"}
    assert flagged == {"first_name", "last_name", "email"}
    film = profile_columns(pagila_tables["film"], reader)
    assert film["rating"].distinct is not None
    assert set(film["rating"].distinct.values) == {"G", "PG", "PG-13", "R", "NC-17"}
    assert film["title"].distinct is None


def test_sakila_tables_and_profiles(sakila: pymysql.Connection, sakila_tables: dict[str, RawTable]):
    assert sum(table.kind == "table" for table in sakila_tables.values()) == 16
    assert targets(sakila_tables["payment"])[("customer_id",)] == "sakila.customer"
    assert sakila_tables["customer_list"].comment is None
    reader = MySQLValueReader(sakila)
    staff = profile_columns(sakila_tables["staff"], reader)
    assert {"first_name", "last_name", "email", "username", "password"} == {
        name for name, profile in staff.items() if profile.pii != "none"
    }
    rating = profile_columns(sakila_tables["film"], reader)["rating"].distinct
    assert rating is not None
    assert "PG-13" in rating.values


def test_schema_without_tables_is_empty(sakila: pymysql.Connection, pagila: psycopg.Connection):
    assert list(introspect_postgres(pagila, ["nowhere"])) == []
    assert list(introspect_mysql(sakila, ["nowhere"])) == []
    assert list(introspect_mysql(sakila, [])) == []


def test_slow_column_gives_nothing(pagila: psycopg.Connection, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("dbsay.adapters.sql.postgres.SAMPLE_TIMEOUT_MS", 1)
    reader = PostgresValueReader(pagila)
    view = TableRef(schema="public", name="actor_info")
    assert reader.first_values(view, "film_info", 200) == []
    assert pagila.execute("select 1").fetchone() == (1,)
    pagila.rollback()


def test_scale_schema_matches_its_ground_truth():
    with connect_postgres(load_settings(), "scale") as connection:
        tables = {str(table.ref): table for table in introspect_postgres(connection)}
    assert len(tables) > 800
    declared = {
        (item["source"], *item["source_columns"], item["target"])
        for item in json.loads(GROUND_TRUTH.read_text())["relationships"]
        if item["declared"]
    }
    found = {
        (name, *key.columns, str(key.target))
        for name, table in tables.items()
        for key in table.foreign_keys
        if not name.startswith("public.")
    }
    assert found == declared


def test_postgres_sampling_is_read_only_and_timed_on_autocommit(monkeypatch: pytest.MonkeyPatch):
    with connect_postgres(load_settings(), "pagila") as connection:
        connection.autocommit = True
        reader = PostgresValueReader(connection)

        def run(query: str) -> list[str]:
            monkeypatch.setattr("dbsay.adapters.sql.postgres.first_query", lambda *_: query)
            return reader.first_values(TableRef(schema="public", name="film"), "title", 1)

        assert run("select current_setting('transaction_read_only')") == ["on"]
        monkeypatch.setattr("dbsay.adapters.sql.postgres.SAMPLE_TIMEOUT_MS", 50)
        assert run("select 'late' from pg_sleep(1)") == []


def test_mysql_sampling_is_read_only(monkeypatch: pytest.MonkeyPatch):
    delete = "delete from sandbox.payment where false"
    monkeypatch.setattr("dbsay.adapters.sql.mysql.first_query", lambda *_: delete)
    with (
        connect_mysql(load_settings(), "write") as connection,
        pytest.raises(QueryFailed, match="READ ONLY"),
    ):
        MySQLValueReader(connection).first_values(
            TableRef(schema="sandbox", name="payment"), "x", 1
        )
