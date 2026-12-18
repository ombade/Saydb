"""Limits and error handling of the read path on Sakila. Every query goes through the guard."""

import json
import time
import traceback
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pymysql
import pytest
from dbsay.adapters.base import ReadLimits
from dbsay.adapters.sql.common import run_read
from dbsay.errors import QueryFailed, QueryTimeout
from dbsay.guard import GuardContext, GuardedQuery, check
from dbsay.models import TableRef
from proto.config import load_settings
from proto.db import connect_mysql, connect_postgres

pytestmark = pytest.mark.integration

TABLES: dict[TableRef, dict[str, str]] = {
    TableRef(schema=name.split(".")[0], name=name.split(".")[1]): columns
    for name, columns in json.loads(
        (Path(__file__).parents[1] / "fixtures/sakila_schema.json").read_text()
    ).items()
}
# Not count(*): MySQL multiplies the table sizes for that and is done in 10 ms.
SLOW = "select sum(a.rental_id + b.rental_id + c.rental_id) from rental a, rental b, rental c"
PAIRS = "select a.rental_id, b.rental_id from rental a cross join rental b"


@pytest.fixture
def connection() -> Iterator[pymysql.Connection]:
    with connect_mysql(load_settings()) as open_connection:
        yield open_connection


def guarded(
    sql: str,
    tables: dict[TableRef, dict[str, str]] = TABLES,
    default_schema: str = "sakila",
    row_cap: int = 1_000_000,
) -> GuardedQuery:
    decision = check(
        sql,
        GuardContext(tables, default_schema=default_schema, dialect="mysql", row_cap=row_cap),
    )
    assert decision.guarded is not None, decision.reasons
    return decision.guarded


def fetch_value(connection: pymysql.Connection, sql: str) -> object:
    with connection.cursor() as cursor:
        cursor.execute(sql)
        row = cursor.fetchone()
    assert row is not None
    return row[0]


def test_returns_columns_and_rows(connection: pymysql.Connection):
    result = run_read(
        connection, guarded("select title, length from film where title like '%dragon s%'")
    )
    assert result.columns == ("title", "length")
    assert [row[0] for row in result.rows] == ["DRAGON SQUAD"]
    assert not result.truncated


def test_empty_result_still_has_columns(connection: pymysql.Connection):
    result = run_read(connection, guarded("select title from film where length > 240"))
    assert (result.columns, result.rows, result.truncated) == (("title",), [], False)


def test_columns_with_the_same_name_are_all_returned(connection: pymysql.Connection):
    result = run_read(
        connection,
        guarded("select a.first_name, c.first_name from actor a, customer c", row_cap=2),
        ReadLimits(row_cap=2),
    )
    assert result.columns == ("first_name", "first_name")
    assert len(result.rows) == 2
    assert result.truncated


def test_result_is_cut_at_the_row_cap_and_the_connection_still_works(
    connection: pymysql.Connection,
):
    result = run_read(connection, guarded(PAIRS, row_cap=100_000), ReadLimits(row_cap=1_000))
    assert len(result.rows) == 1_000
    assert result.truncated
    assert run_read(connection, guarded("select 1")).rows == [(1,)]


def test_result_of_exactly_the_cap_is_not_truncated(connection: pymysql.Connection):
    result = run_read(connection, guarded("select title from film"), ReadLimits(row_cap=1_000))
    assert len(result.rows) == 1_000
    assert not result.truncated


def test_reading_past_a_huge_result_stops_at_the_time_limit(connection: pymysql.Connection):
    # 257 million pairs. The rows up to the cap arrive at once; the rest must not hold us up.
    # Reading them all takes many minutes. Coverage makes the client slow, hence 30 and not 5.
    started = time.monotonic()
    limits = ReadLimits(row_cap=10, statement_timeout_ms=500)
    result = run_read(connection, guarded(PAIRS, row_cap=1_000_000_000), limits)
    assert time.monotonic() - started < 30
    assert len(result.rows) == 10
    assert result.truncated
    assert run_read(connection, guarded("select 1")).rows == [(1,)]


@pytest.mark.parametrize(
    "sql",
    [SLOW, SLOW.join(["with slow as (", ") select * from slow"]), f"(select 1) union all ({SLOW})"],
    ids=["plain", "cte", "union"],
)
def test_slow_query_is_stopped_and_the_connection_still_works(
    connection: pymysql.Connection, sql: str
):
    with pytest.raises(QueryTimeout, match="200 ms"):
        run_read(connection, guarded(sql), ReadLimits(statement_timeout_ms=200))
    assert run_read(connection, guarded("select 1")).rows == [(1,)]


def test_the_transaction_is_read_only_and_rolled_back(
    connection: pymysql.Connection, monkeypatch: pytest.MonkeyPatch
):
    statements: list[str] = []
    original = pymysql.Connection.query

    def record(self: pymysql.Connection, sql: str, unbuffered: bool = False) -> int:
        statements.append(sql)
        return original(self, sql, unbuffered)

    monkeypatch.setattr(pymysql.Connection, "query", record)
    rollbacks = []
    monkeypatch.setattr(connection, "rollback", lambda: rollbacks.append(len(statements)))
    run_read(connection, guarded("select 1"))
    assert statements[-2:] == ["start transaction read only", "SELECT 1 LIMIT 1000001"]
    assert rollbacks == [len(statements)]


def test_an_open_transaction_is_not_committed(connection: pymysql.Connection):
    with connection.cursor() as cursor:
        cursor.execute("start transaction")
        with pytest.raises(QueryFailed, match="middle of a transaction"):
            run_read(connection, guarded("select 1"))
        connection.rollback()
    assert run_read(connection, guarded("select 1")).rows == [(1,)]


def test_session_modes_that_change_how_text_is_read_are_turned_off(
    connection: pymysql.Connection,
):
    with connection.cursor() as cursor:
        cursor.execute(
            "set session sql_mode ="
            " 'ANSI_QUOTES,PIPES_AS_CONCAT,NO_BACKSLASH_ESCAPES,HIGH_NOT_PRECEDENCE'"
        )
    query = guarded(r"""select 'a\\b' as a, "text" as b, not 1 between 2 and 3 as c""")
    assert run_read(connection, query).rows == [("a\\b", "text", 1)]


def test_text_outside_the_connection_charset_arrives(connection: pymysql.Connection):
    connection.set_character_set("latin1")
    assert run_read(connection, guarded("select '\U0001f600 é' as a")).rows == [("\U0001f600 é",)]


def test_names_resolve_to_the_schema_the_guard_used(connection: pymysql.Connection):
    # film exists only in sakila, which is where the connection starts. Tell the guard it's in
    # sandbox: the query has to fail there, and not quietly read sakila.film.
    tables = {**TABLES, TableRef(schema="sandbox", name="film"): {"title": "varchar"}}
    query = guarded("select title from film", tables, default_schema="sandbox")
    with pytest.raises(QueryFailed, match=r"Table 'sandbox\.film' doesn't exist") as caught:
        run_read(connection, query)
    assert caught.value.missing_object


def test_error_is_scrubbed_everywhere(connection: pymysql.Connection):
    query = guarded("select title from film where last_update = 'mary@x.org'")
    with pytest.raises(QueryFailed) as caught:
        run_read(connection, query)
    assert caught.value.message == "Incorrect TIMESTAMP value: '<str>'"
    assert caught.value.sqlstate == "HY000"
    assert caught.value.__context__ is None
    assert "mary@x.org" not in "".join(traceback.format_exception(caught.value))


def test_missing_column_is_marked_as_a_stale_schema(connection: pymysql.Connection):
    stale = {**TABLES, TableRef(schema="sakila", name="film"): {"loyalty": "text"}}
    with pytest.raises(QueryFailed, match="Unknown column 'loyalty' in 'field list'") as caught:
        run_read(connection, guarded("select loyalty from film", stale))
    assert caught.value.missing_object


@pytest.mark.parametrize("sql", ["select 1", b"select 1", None])
def test_plain_sql_is_refused(connection: pymysql.Connection, sql: object):
    with pytest.raises(TypeError, match="GuardedQuery"):
        run_read(connection, sql)  # type: ignore[arg-type]


def test_a_query_checked_for_the_other_database_is_refused(connection: pymysql.Connection):
    for_postgres = check("select 1", GuardContext(tables={})).guarded
    assert for_postgres is not None
    with pytest.raises(TypeError, match="checked for postgres"):
        run_read(connection, for_postgres)
    postgres: psycopg.Connection
    with (
        connect_postgres(load_settings(), "pagila") as postgres,
        pytest.raises(TypeError, match="checked for mysql"),
    ):
        run_read(postgres, guarded("select 1"))
