"""Run a guarded read on Postgres or MySQL with a time limit and a row cap (LLD 9.7)."""

import time
from dataclasses import dataclass
from typing import Any

import psycopg
import pymysql
from pymysql.constants import ER, SERVER_STATUS
from pymysql.cursors import SSCursor

from dbsay.errors import DbSayError, QueryFailed, QueryTimeout
from dbsay.guard import GuardedQuery
from dbsay.security.scrub import scrub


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


Rows = tuple[tuple[str, ...], list[tuple[Any, ...]]]

# The guard reads MySQL text the way the default mode does. ANSI_QUOTES, PIPES_AS_CONCAT,
# NO_BACKSLASH_ESCAPES and HIGH_NOT_PRECEDENCE would each make the server read it differently.
MYSQL_MODE = "ONLY_FULL_GROUP_BY"


def run_read(
    connection: psycopg.Connection | pymysql.Connection,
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
    is_mysql = isinstance(connection, pymysql.Connection)
    if guarded.dialect != ("mysql" if is_mysql else "postgres"):
        raise TypeError(f"this query was checked for {guarded.dialect}, not for this connection")
    limits = limits or ReadLimits()
    started = time.monotonic()
    result: Rows | DbSayError
    if isinstance(connection, pymysql.Connection):
        result = _read_mysql(connection, guarded, limits)
    else:
        result = _read_postgres(connection, guarded, limits)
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


def _read_postgres(
    connection: psycopg.Connection, guarded: GuardedQuery, limits: ReadLimits
) -> Rows | DbSayError:
    try:
        connection.read_only = True
        _set_local(connection, guarded, limits)
        with connection.cursor(name="dbsay_read", scrollable=False) as cursor:
            cursor.execute(guarded.sql.encode())
            rows = cursor.fetchmany(limits.row_cap + 1)
            return tuple(column.name for column in cursor.description or ()), rows
    except psycopg.Error as error:
        if isinstance(error, psycopg.errors.QueryCanceled):
            return _timeout(limits)
        return QueryFailed(scrub(str(error)), sqlstate=error.sqlstate)
    finally:
        if not connection.closed:
            connection.rollback()


def _set_local(connection: psycopg.Connection, guarded: GuardedQuery, limits: ReadLimits) -> None:
    timeout = str(limits.statement_timeout_ms)
    connection.execute(
        "select set_config('search_path', quote_ident(%s), true),"
        " set_config('statement_timeout', %s, true),"
        " set_config('idle_in_transaction_session_timeout', %s, true)",
        [guarded.default_schema, timeout, timeout],
    )


def _read_mysql(
    connection: pymysql.Connection, guarded: GuardedQuery, limits: ReadLimits
) -> Rows | DbSayError:
    # START TRANSACTION would commit whatever the caller has open.
    status: int = getattr(connection, "server_status", 0)  # missing from the type stubs
    if status & SERVER_STATUS.SERVER_STATUS_IN_TRANS:
        return QueryFailed("the connection is in the middle of a transaction")
    try:
        _prepare_mysql_session(connection, guarded, limits)
        # An unbuffered cursor has to read the rest of the result before the connection can be
        # used again, so closing it early on a huge result waits. Two things bound that wait: the
        # LIMIT the guard put in the SQL, and the time limit, which keeps running meanwhile.
        with connection.cursor(SSCursor) as cursor:
            cursor.execute(guarded.sql)
            rows = list(cursor.fetchmany(limits.row_cap + 1))
            return tuple(column[0] for column in cursor.description or ()), rows
    except pymysql.MySQLError as error:
        return _translate_mysql(error, limits)
    finally:
        if connection.open:
            connection.rollback()


def _prepare_mysql_session(
    connection: pymysql.Connection, guarded: GuardedQuery, limits: ReadLimits
) -> None:
    if connection.charset != "utf8mb4":
        connection.set_character_set("utf8mb4")
    connection.select_db(guarded.default_schema)
    with connection.cursor() as cursor:
        cursor.execute(
            "set session sql_mode = %s, session max_execution_time = %s",
            (MYSQL_MODE, limits.statement_timeout_ms),
        )
        cursor.execute("start transaction read only")


def _translate_mysql(error: pymysql.MySQLError, limits: ReadLimits) -> DbSayError:
    code, message = error.args if len(error.args) == 2 else (None, str(error))
    if code == ER.QUERY_TIMEOUT:
        return _timeout(limits)
    sqlstate = getattr(error, "sqlstate", None)
    return QueryFailed(scrub(str(message), "mysql"), sqlstate=sqlstate)


def _timeout(limits: ReadLimits) -> QueryTimeout:
    return QueryTimeout(
        f"the query was stopped after {limits.statement_timeout_ms} ms",
        hint="Narrow the question, for example to a shorter period.",
    )
