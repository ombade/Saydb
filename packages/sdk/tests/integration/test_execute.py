"""Limits and error handling of the read path on Pagila. Every query goes through the guard."""

import json
import traceback
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from dbsay.adapters.base import ReadLimits
from dbsay.adapters.sql.common import run_read
from dbsay.errors import QueryFailed, QueryTimeout
from dbsay.guard import GuardContext, GuardedQuery, check
from dbsay.models import TableRef
from proto.config import load_settings
from proto.db import connect_postgres

pytestmark = pytest.mark.integration

TABLES: dict[TableRef, dict[str, str]] = {
    TableRef(schema=name.split(".")[0], name=name.split(".")[1]): columns
    for name, columns in json.loads(
        (Path(__file__).parents[1] / "fixtures/pagila_schema.json").read_text()
    ).items()
}


@pytest.fixture
def connection() -> Iterator[psycopg.Connection]:
    with connect_postgres(load_settings(), "pagila") as open_connection:
        yield open_connection


def guarded(sql: str, **options: object) -> GuardedQuery:
    decision = check(sql, GuardContext(tables=TABLES, row_cap=1_000_000, **options))  # type: ignore[arg-type]
    assert decision.guarded is not None, decision.reasons
    return decision.guarded


def test_returns_columns_and_rows(connection: psycopg.Connection):
    result = run_read(
        connection, guarded("select title, length from film where title ilike '%dragon s%'")
    )
    assert result.columns == ("title", "length")
    assert [row[0] for row in result.rows] == ["DRAGON SQUAD"]
    assert not result.truncated


def test_empty_result_still_has_columns(connection: psycopg.Connection):
    result = run_read(connection, guarded("select title from film where length > 240"))
    assert (result.columns, result.rows, result.truncated) == (("title",), [], False)


def test_large_result_is_cut_at_the_row_cap(connection: psycopg.Connection):
    query = guarded("select n from generate_series(1, 100000) as numbers(n)")
    result = run_read(connection, query, ReadLimits(row_cap=1_000))
    assert len(result.rows) == 1_000
    assert result.truncated


def test_result_of_exactly_the_cap_is_not_truncated(connection: psycopg.Connection):
    query = guarded("select n from generate_series(1, 1000) as numbers(n)")
    result = run_read(connection, query, ReadLimits(row_cap=1_000))
    assert len(result.rows) == 1_000
    assert not result.truncated


def test_slow_query_is_stopped_and_the_connection_still_works(connection: psycopg.Connection):
    slow = guarded("select count(*) from rental a cross join rental b cross join rental c")
    with pytest.raises(QueryTimeout, match="200 ms"):
        run_read(connection, slow, ReadLimits(statement_timeout_ms=200))
    assert run_read(connection, guarded("select 1")).rows == [(1,)]


def test_the_transaction_is_read_only_and_settings_do_not_leak(connection: psycopg.Connection):
    run_read(connection, guarded("select 1"), ReadLimits(statement_timeout_ms=200))
    assert connection.execute("show statement_timeout").fetchone() == ("0",)
    assert connection.execute("show transaction_read_only").fetchone() == ("on",)


def test_names_resolve_to_the_schema_the_guard_used(connection: psycopg.Connection):
    # film exists only in public. Tell the guard it's in sandbox: the query has to fail there, and
    # not quietly read public.film, which the guard never checked.
    tables = {**TABLES, TableRef(schema="sandbox", name="film"): {"title": "text"}}
    decision = check("select title from film", GuardContext(tables, default_schema="sandbox"))
    assert decision.guarded is not None
    with pytest.raises(QueryFailed, match='relation "film" does not exist'):
        run_read(connection, decision.guarded)


def test_error_is_scrubbed_everywhere(connection: psycopg.Connection):
    query = guarded("select customer_id from customer where customer_id = 'mary@x.org'")
    with pytest.raises(QueryFailed) as caught:
        run_read(connection, query)
    assert caught.value.message == 'invalid input syntax for type integer: "<str>"'
    assert caught.value.sqlstate == "22P02"
    assert caught.value.__context__ is None
    report = "".join(traceback.format_exception(caught.value))
    assert "mary@x.org" not in report


def test_missing_column_is_marked_as_a_stale_schema(connection: psycopg.Connection):
    stale = {**TABLES, TableRef(schema="public", name="film"): {"loyalty": "text"}}
    decision = check("select loyalty from film", GuardContext(tables=stale))
    assert decision.guarded is not None
    with pytest.raises(QueryFailed, match='column "loyalty" does not exist') as caught:
        run_read(connection, decision.guarded)
    assert caught.value.missing_object


@pytest.mark.parametrize("sql", ["select 1", b"select 1", None])
def test_plain_sql_is_refused(connection: psycopg.Connection, sql: object):
    with pytest.raises(TypeError, match="GuardedQuery"):
        run_read(connection, sql)  # type: ignore[arg-type]
