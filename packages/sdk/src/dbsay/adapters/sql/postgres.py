"""Postgres: reads, catalog readers and the adapter."""

import json
from collections.abc import Callable, Iterable, Iterator
from contextlib import closing, contextmanager
from typing import Any

import psycopg

from dbsay.adapters.base import ConnectionInfo, ExplainResult, ReadLimits, ReadResult
from dbsay.adapters.sql.common import Rows, raise_outside, run_read, timeout_error
from dbsay.adapters.sql.introspect_pg import introspect_postgres
from dbsay.adapters.sql.privileges import PrivilegeReport, check_postgres
from dbsay.errors import DbSayError, QueryFailed, WritesDisabled
from dbsay.guard import GuardContext, GuardedQuery
from dbsay.guard.writes import parse_write
from dbsay.ingestion.relationships import overlap_query
from dbsay.ingestion.sampling import (
    SAMPLE_TIMEOUT_MS,
    distinct_query,
    first_query,
    split_counts,
)
from dbsay.models import Dialect, RawTable, TableRef
from dbsay.security.scrub import scrub
from dbsay.writes.database import open_connection
from dbsay.writes.executor import run_write
from dbsay.writes.models import WriteLimits, WritePreview
from dbsay.writes.preview import build_preview

Connect = Callable[[], psycopg.Connection]


def read_postgres(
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
            return timeout_error(limits)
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


class PostgresValueReader:
    """Reads values in short read-only transactions. A slow column yields nothing, not an error."""

    def __init__(self, connection: psycopg.Connection) -> None:
        self._connection = connection

    def first_values(self, table: TableRef, column: str, limit: int) -> list[str]:
        return [value for (value,) in self._run(first_query(table, column, limit, "postgres"))]

    def distinct_values(
        self, table: TableRef, column: str, limit: int, sample_rows: int
    ) -> tuple[list[str], int]:
        return split_counts(
            self._run(distinct_query(table, column, limit, sample_rows, "postgres"))
        )

    def _run(self, query: str) -> list[tuple[Any, ...]]:
        self._connection.rollback()
        try:
            # An explicit block, because `set local` does nothing on an autocommit connection.
            with self._connection.transaction():
                self._connection.execute("set transaction read only")
                self._connection.execute(
                    f"set local statement_timeout = {SAMPLE_TIMEOUT_MS}".encode()
                )
                return self._connection.execute(query.encode()).fetchall()
        except psycopg.errors.QueryCanceled:
            return []  # a slow column has no values; the others still do
        except psycopg.Error as error:
            failure = QueryFailed(scrub(str(error)), sqlstate=error.sqlstate)
        raise failure


class PostgresOverlapReader:
    """Counts in short read-only transactions. Rolls back whatever the connection had open."""

    def __init__(self, connection: psycopg.Connection) -> None:
        self._connection = connection

    def count_overlap(
        self, source: TableRef, column: str, target: TableRef, target_column: str
    ) -> tuple[int, int]:
        query = overlap_query(source, column, target, target_column, "postgres")
        self._connection.rollback()
        try:
            with self._connection.transaction():
                self._connection.execute("set transaction read only")
                self._connection.execute(
                    f"set local statement_timeout = {SAMPLE_TIMEOUT_MS}".encode()
                )
                row = self._connection.execute(query.encode()).fetchone()
        except (psycopg.errors.QueryCanceled, psycopg.errors.IndeterminateCollation):
            return 0, 0
        return (row[0], row[1]) if row else (0, 0)


class PostgresSource:
    def __init__(self, connection: psycopg.Connection, schemas: list[str] | None = None) -> None:
        self._connection = connection
        self._schemas = schemas
        self.values = PostgresValueReader(connection)
        self.overlaps = PostgresOverlapReader(connection)

    def tables(self) -> Iterable[RawTable]:
        return introspect_postgres(self._connection, self._schemas)


class PostgresAdapter:
    """`read` and `write` open a new connection each time; `write` is None without writes."""

    dialect: Dialect = "postgres"

    def __init__(self, read: Connect, write: Connect | None = None) -> None:
        self._read = read
        self._write = write

    @property
    def writes_enabled(self) -> bool:
        return self._write is not None

    def check_connection(self) -> ConnectionInfo:
        with self._connection() as connection:
            row = connection.execute(
                "select current_setting('server_version'), current_database(), current_user,"
                " coalesce(current_schema(), '')"
            ).fetchone()
        assert row is not None  # noqa: S101 - always one row
        return ConnectionInfo("postgres", *row)

    def check_privileges(self, schemas: list[str] | None = None) -> PrivilegeReport:
        with self._connection() as connection:
            return check_postgres(connection, schemas)

    @contextmanager
    def source(self, schemas: list[str] | None = None) -> Iterator[PostgresSource]:
        with self._connection() as connection:
            yield PostgresSource(connection, schemas)

    def run_read(self, guarded: GuardedQuery, limits: ReadLimits | None = None) -> ReadResult:
        with self._connection() as connection:
            return run_read(connection, guarded, limits)

    def explain(self, guarded: GuardedQuery, limits: ReadLimits | None = None) -> ExplainResult:
        if not isinstance(guarded, GuardedQuery) or guarded.kind != "read":
            raise TypeError("explain only accepts a GuardedQuery read")
        limits = limits or ReadLimits()
        result: Any
        with self._connection() as connection:
            try:
                connection.read_only = True
                _set_local(connection, guarded, limits)
                row = connection.execute(f"explain (format json) {guarded.sql}".encode()).fetchone()
                result = row[0][0]["Plan"] if row else {}
            except psycopg.Error as error:
                result = _failed(error, limits)
            finally:
                if not connection.closed:
                    connection.rollback()
        raise_outside(result)
        return ExplainResult(
            plan=json.dumps(result),
            estimated_rows=result.get("Plan Rows"),
            cost=result.get("Total Cost"),
        )

    def preview_write(
        self, guarded: GuardedQuery, context: GuardContext, limits: WriteLimits
    ) -> tuple[WritePreview, str]:
        self._write_credential()
        with closing(open_connection(self._read)) as connection:
            return build_preview(connection, parse_write(guarded, context), context, limits)

    def run_write(
        self,
        guarded: GuardedQuery,
        context: GuardContext,
        *,
        expected_rows: int,
        expected_ids: str,
        limits: WriteLimits,
        before_commit: Callable[[str], None],
    ) -> str:
        connection = open_connection(self._write_credential())
        return run_write(
            connection,
            guarded,
            parse_write(guarded, context),
            context,
            expected_rows=expected_rows,
            expected_ids=expected_ids,
            limits=limits,
            before_commit=before_commit,
        )

    def close(self) -> None:
        """Nothing is kept open between calls."""

    def _connection(self) -> closing[psycopg.Connection]:
        return closing(open_connection(self._read))

    def _write_credential(self) -> Connect:
        if self._write is None:
            raise WritesDisabled(
                "writes are turned off, because this connection has no write credential",
                hint="Set a write DSN that uses its own database role.",
            )
        return self._write


def _failed(error: psycopg.Error, limits: ReadLimits) -> DbSayError:
    if isinstance(error, psycopg.errors.QueryCanceled):
        return timeout_error(limits)
    return QueryFailed(scrub(str(error)), sqlstate=error.sqlstate)
