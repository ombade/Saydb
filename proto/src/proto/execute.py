"""Run a guarded read on Postgres with a time limit and a row cap (LLD 9.7)."""

import time
from dataclasses import dataclass
from typing import Any

import psycopg

from proto.errors import DbSayError, QueryFailed, QueryTimeout
from proto.guard import GuardedSQL
from proto.scrub import scrub


@dataclass(frozen=True)
class ReadLimits:
    statement_timeout_ms: int = 15_000
    row_cap: int = 1_000


@dataclass(frozen=True)
class ReadResult:
    columns: tuple[str, ...]
    rows: list[tuple[Any, ...]]
    truncated: bool
    elapsed_ms: float


def run_read(
    connection: psycopg.Connection, guarded: GuardedSQL, limits: ReadLimits | None = None
) -> ReadResult:
    """Run the query in a read-only transaction that is always rolled back.

    Needs an idle connection made with the read credential. Raises TypeError for anything the
    guard didn't approve as a read, QueryTimeout, or QueryFailed with a scrubbed message.
    """
    if not isinstance(guarded, GuardedSQL) or guarded.kind != "read":
        raise TypeError("run_read only accepts a GuardedSQL read")
    limits = limits or ReadLimits()
    started = time.monotonic()
    try:
        connection.read_only = True
        _set_local(connection, guarded, limits)
        with connection.cursor(name="dbsay_read", scrollable=False) as cursor:
            cursor.execute(guarded.sql.encode())
            rows = cursor.fetchmany(limits.row_cap + 1)
            columns = tuple(column.name for column in cursor.description or ())
        failure = None
    except psycopg.Error as error:
        failure = _translate(error, limits)
    finally:
        if not connection.closed:
            connection.rollback()
    # Raised outside the except block, or the original error would ride along as __context__ and
    # put the unscrubbed text into tracebacks and logs.
    if failure is not None:
        raise failure
    return ReadResult(
        columns=columns,
        rows=rows[: limits.row_cap],
        truncated=len(rows) > limits.row_cap,
        elapsed_ms=(time.monotonic() - started) * 1000,
    )


def _set_local(connection: psycopg.Connection, guarded: GuardedSQL, limits: ReadLimits) -> None:
    timeout = str(limits.statement_timeout_ms)
    connection.execute(
        "select set_config('search_path', quote_ident(%s), true),"
        " set_config('statement_timeout', %s, true),"
        " set_config('idle_in_transaction_session_timeout', %s, true)",
        [guarded.default_schema, timeout, timeout],
    )


def _translate(error: psycopg.Error, limits: ReadLimits) -> DbSayError:
    if isinstance(error, psycopg.errors.QueryCanceled):
        return QueryTimeout(
            f"the query was stopped after {limits.statement_timeout_ms} ms",
            hint="Narrow the question, for example to a shorter period.",
        )
    return QueryFailed(scrub(str(error)), sqlstate=error.sqlstate)
