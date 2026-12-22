"""Reads on Postgres and MySQL with a time limit and a row cap (LLD 9.7)."""

import time
from typing import TYPE_CHECKING, Any

import psycopg

from dbsay.adapters.base import ReadLimits, ReadResult
from dbsay.errors import DbSayError, QueryTimeout
from dbsay.guard import GuardedQuery

if TYPE_CHECKING:
    import pymysql


Rows = tuple[tuple[str, ...], list[tuple[Any, ...]]]


def run_read(
    connection: "psycopg.Connection | pymysql.Connection",
    guarded: GuardedQuery,
    limits: ReadLimits | None = None,
) -> ReadResult:
    """Run the query in a read-only transaction that is always rolled back.

    Needs an idle connection made with the read credential, to the kind of database the guard
    checked the query for. On MySQL it leaves the connection with the guard's default schema,
    sql_mode, character set and time limit. Raises TypeError for anything the guard didn't approve
    as a read, QueryTimeout, or QueryFailed with a scrubbed message.
    """
    if not isinstance(guarded, GuardedQuery) or guarded.kind != "read":
        raise TypeError("run_read only accepts a GuardedQuery read")
    is_mysql = not isinstance(connection, psycopg.Connection)
    if guarded.dialect != ("mysql" if is_mysql else "postgres"):
        raise TypeError(f"this query was checked for {guarded.dialect}, not for this connection")
    limits = limits or ReadLimits()
    started = time.monotonic()
    result: Rows | DbSayError
    if isinstance(connection, psycopg.Connection):
        from dbsay.adapters.sql.postgres import read_postgres

        result = read_postgres(connection, guarded, limits)
    else:
        # Imported here, because pymysql is an extra that Postgres users don't install.
        from dbsay.adapters.sql.mysql import read_mysql

        result = read_mysql(connection, guarded, limits)
    # Raised here and not in an except block, or the original error would ride along as
    # __context__ and put the unscrubbed text into tracebacks and logs.
    if isinstance(result, DbSayError):
        raise result
    columns, rows = result
    return ReadResult(
        columns=columns,
        rows=rows[: limits.row_cap],
        truncated=len(rows) > limits.row_cap,
        elapsed_ms=(time.monotonic() - started) * 1000,
    )


def timeout_error(limits: ReadLimits) -> QueryTimeout:
    return QueryTimeout(
        f"the query was stopped after {limits.statement_timeout_ms} ms",
        hint="Narrow the question, for example to a shorter period.",
    )


def raise_outside(result: object) -> None:
    """Raise an error that was returned instead of raised inside an except block.

    Raising it there would attach the driver's error as __context__, and with it the unscrubbed
    text, to tracebacks and logs.
    """
    if isinstance(result, DbSayError):
        raise result
