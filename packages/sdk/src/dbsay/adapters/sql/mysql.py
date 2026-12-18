"""MySQL: reads, catalog readers and the adapter. Needs the `mysql` extra (pymysql)."""

import json
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import closing, contextmanager
from typing import Any

import pymysql
from pymysql.constants import ER, SERVER_STATUS
from pymysql.cursors import SSCursor

from dbsay.adapters.base import ConnectionInfo, ExplainResult, ReadLimits, ReadResult
from dbsay.adapters.sql.common import Rows, raise_outside, run_read, timeout_error
from dbsay.adapters.sql.introspect_mysql import introspect_mysql
from dbsay.adapters.sql.privileges import PrivilegeReport, check_mysql
from dbsay.errors import ConnectionFailed, DbSayError, QueryFailed, WritesDisabled
from dbsay.guard import GuardContext, GuardedQuery
from dbsay.ingestion.relationships import overlap_query
from dbsay.ingestion.sampling import (
    SAMPLE_TIMEOUT_MS,
    distinct_query,
    first_query,
    split_counts,
)
from dbsay.models import Dialect, RawTable, TableRef
from dbsay.security.scrub import scrub
from dbsay.writes.models import WriteLimits, WritePreview

Connect = Callable[[], pymysql.Connection]
MYSQL_TIMEOUT_ERRORS = {3024, 1317}
MYSQL_MIXED_COLLATIONS = 1267
NO_WRITES = "writes on MySQL are not supported yet"

# The guard reads MySQL text the way the default mode does. ANSI_QUOTES, PIPES_AS_CONCAT,
# NO_BACKSLASH_ESCAPES and HIGH_NOT_PRECEDENCE would each make the server read it differently.
MYSQL_MODE = "ONLY_FULL_GROUP_BY"


def read_mysql(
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
        return timeout_error(limits)
    sqlstate = getattr(error, "sqlstate", None)
    return QueryFailed(scrub(str(message), "mysql"), sqlstate=sqlstate)


class MySQLValueReader:
    """The same for MySQL, where the time limit is a hint on the statement."""

    def __init__(self, connection: pymysql.Connection) -> None:
        self._connection = connection

    def first_values(self, table: TableRef, column: str, limit: int) -> list[str]:
        return [value for (value,) in self._run(first_query(table, column, limit, "mysql"))]

    def distinct_values(
        self, table: TableRef, column: str, limit: int, sample_rows: int
    ) -> tuple[list[str], int]:
        query = distinct_query(table, column, limit, sample_rows, "mysql")
        return split_counts(self._run(query))

    def _run(self, query: str) -> Sequence[tuple[Any, ...]]:
        hint = f"select /*+ MAX_EXECUTION_TIME({SAMPLE_TIMEOUT_MS}) */"
        self._connection.rollback()
        with self._connection.cursor() as cursor:
            try:
                cursor.execute("start transaction read only")
                cursor.execute(query.replace("select", hint, 1))
                return cursor.fetchall()
            except pymysql.MySQLError as error:
                if error.args and error.args[0] in MYSQL_TIMEOUT_ERRORS:
                    return ()  # a slow column has no values; the others still do
                failure = _translate_mysql(error, ReadLimits(SAMPLE_TIMEOUT_MS))
            finally:
                self._connection.rollback()
        raise failure


class MySQLOverlapReader:
    """The same for MySQL, where the time limit is a hint on the statement."""

    def __init__(self, connection: pymysql.Connection) -> None:
        self._connection = connection

    def count_overlap(
        self, source: TableRef, column: str, target: TableRef, target_column: str
    ) -> tuple[int, int]:
        query = overlap_query(source, column, target, target_column, "mysql")
        hint = f"select /*+ MAX_EXECUTION_TIME({SAMPLE_TIMEOUT_MS}) */"
        self._connection.rollback()
        with self._connection.cursor() as cursor:
            try:
                cursor.execute("start transaction read only")
                cursor.execute(query.replace("select", hint, 1))
                row = cursor.fetchone()
            except pymysql.err.OperationalError as error:
                if error.args[0] in {*MYSQL_TIMEOUT_ERRORS, MYSQL_MIXED_COLLATIONS}:
                    return 0, 0
                raise
            finally:
                self._connection.rollback()
        return (row[0], row[1]) if row else (0, 0)


class MySQLSource:
    """`schemas` are MySQL databases."""

    def __init__(self, connection: pymysql.Connection, schemas: list[str] | None = None) -> None:
        self._connection = connection
        self._schemas = schemas
        self.values = MySQLValueReader(connection)
        self.overlaps = MySQLOverlapReader(connection)

    def tables(self) -> Iterable[RawTable]:
        tables = list(introspect_mysql(self._connection, self._schemas))
        self._connection.rollback()  # the readers start their own read-only transactions
        return tables


class MySQLAdapter:
    """Reads only for now. `read` opens a new connection each time."""

    dialect: Dialect = "mysql"
    writes_enabled = False

    def __init__(self, read: Connect, write: Connect | None = None) -> None:
        self._read = read
        self._has_write = write is not None

    def check_connection(self) -> ConnectionInfo:
        with self._connection() as connection, connection.cursor() as cursor:
            cursor.execute("select version(), coalesce(database(), ''), current_user()")
            version, database, user = cursor.fetchone() or ("", "", "")
        return ConnectionInfo("mysql", version, database, user, database)

    def check_privileges(self, schemas: list[str] | None = None) -> PrivilegeReport:
        with self._connection() as connection:
            return check_mysql(connection, schemas)

    @contextmanager
    def source(self, schemas: list[str] | None = None) -> Iterator[MySQLSource]:
        with self._connection() as connection:
            yield MySQLSource(connection, schemas)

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
                _prepare_mysql_session(connection, guarded, limits)
                with connection.cursor() as cursor:
                    cursor.execute(f"explain format=json {guarded.sql}")
                    row = cursor.fetchone()
                result = json.loads(row[0]) if row else {}
            except pymysql.MySQLError as error:
                result = _translate_mysql(error, limits)
            finally:
                if connection.open:
                    connection.rollback()
        raise_outside(result)
        cost = result.get("query_block", {}).get("cost_info", {}).get("query_cost")
        return ExplainResult(
            plan=json.dumps(result), estimated_rows=None, cost=float(cost) if cost else None
        )

    def preview_write(
        self, guarded: GuardedQuery, context: GuardContext, limits: WriteLimits
    ) -> tuple[WritePreview, str]:
        raise WritesDisabled(NO_WRITES)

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
        raise WritesDisabled(NO_WRITES)

    def close(self) -> None:
        """Nothing is kept open between calls."""

    def _connection(self) -> closing[pymysql.Connection]:
        try:
            connection = self._read()
        except pymysql.MySQLError as error:
            message = scrub(str(error), "mysql")
        else:
            return closing(connection)
        raise ConnectionFailed(f"could not connect to the database: {message}")
