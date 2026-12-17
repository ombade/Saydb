"""Collect the distinct values of columns like status or country, so a model can filter on them.

Values leave the database only for columns that pass the personal-data rules. The order matters:
the name is checked before any value is read.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any, Protocol

import psycopg
import pymysql
from pydantic import Field

from proto.guard.models import TableRef
from proto.ingest.models import Dialect, Frozen, Pii, RawTable
from proto.ingest.pii import SAMPLE_SIZE, has_personal_name, has_personal_values, is_free_text
from proto.quoting import quote_identifier

MAX_VALUE_LENGTH = 100
SAMPLE_TIMEOUT_MS = 5_000
MYSQL_TIMEOUT_ERRORS = {3024, 1317}
CHOICE_TYPE = re.compile(
    r"text|tinytext|character|char|varchar|bpchar|enum|set|\"|[a-z_]+\.", re.IGNORECASE
)
KNOWN_OTHER_TYPE = re.compile(
    r"(?:(?:tiny|small|medium|big)?int|integer|serial|numeric|decimal|float|double|real|money|bool"
    r"|bit|date|time|year|interval|uuid|bytea|\w*blob|\w*binary|json|xml|inet|cidr|macaddr|ts"
    r"|point|geometry|\w*range|oid|vector|medium|long)|.*\[\]$",
    re.IGNORECASE,
)


class DistinctValues(Frozen):
    """`complete` is False if only part of the table was read, so other values may exist."""

    values: tuple[str, ...] = Field(repr=False)
    complete: bool


class ColumnProfile(Frozen):
    pii: Pii = "none"
    distinct: DistinctValues | None = None


class ValueReader(Protocol):
    def first_values(self, table: TableRef, column: str, limit: int) -> list[str]: ...

    def distinct_values(
        self, table: TableRef, column: str, limit: int, sample_rows: int
    ) -> tuple[list[str], int]:
        """Return up to `limit` distinct values and the number of rows they came from."""
        ...


def profile_columns(
    table: RawTable,
    reader: ValueReader,
    *,
    max_distinct: int = 25,
    sample_rows: int = 10_000,
    overrides: Mapping[str, Pii] | None = None,
) -> dict[str, ColumnProfile]:
    """Classify every column and collect values for the harmless ones with few distinct values.

    `overrides` holds the user's own decisions by column name. They win over the rules, in both
    directions.
    """
    overrides = overrides or {}
    profiles = {}
    for column in table.columns:
        decided = overrides.get(column.name)
        pii = decided or (
            "likely" if has_personal_name(table.ref.name, column.name, column.data_type) else "none"
        )
        distinct = None
        if pii == "none" and _could_be_choice(column.data_type):
            first = reader.first_values(table.ref, column.name, SAMPLE_SIZE)
            if decided is None and has_personal_values(first):
                pii = "likely"
            elif not is_free_text(column.name, column.data_type):
                distinct = _distinct(table.ref, column.name, reader, max_distinct, sample_rows)
        profiles[column.name] = ColumnProfile(pii=pii, distinct=distinct)
    return profiles


def _could_be_choice(data_type: str) -> bool:
    """Text and enums. A Postgres enum shows up under its own name, so unknown types count too."""
    return bool(CHOICE_TYPE.match(data_type)) or not KNOWN_OTHER_TYPE.match(data_type)


def _distinct(
    table: TableRef, column: str, reader: ValueReader, max_distinct: int, sample_rows: int
) -> DistinctValues | None:
    values, rows = reader.distinct_values(table, column, max_distinct + 1, sample_rows)
    if not values or len(values) > max_distinct:
        return None
    if any(len(value) > MAX_VALUE_LENGTH for value in values):
        return None
    return DistinctValues(values=tuple(sorted(values)), complete=rows < sample_rows)


# The two queries. Names come from the catalog and are quoted; limits are integers.


def _first_query(table: TableRef, column: str, limit: int, dialect: Dialect) -> str:
    name, source, text = _parts(table, column, dialect)
    return (
        f"select cast({name} as {text}) from {source}"  # noqa: S608
        f" where {name} is not null limit {int(limit)}"
    )


def _distinct_query(
    table: TableRef, column: str, limit: int, sample_rows: int, dialect: Dialect
) -> str:
    name, source, text = _parts(table, column, dialect)
    return (
        f"select cast(v as {text}), sum(count(*)) over () from"  # noqa: S608
        f" (select {name} as v from {source} where {name} is not null limit {int(sample_rows)}) s"
        f" group by v limit {int(limit)}"
    )


def _parts(table: TableRef, column: str, dialect: Dialect) -> tuple[str, str, str]:
    source = f"{quote_identifier(table.schema_, dialect)}.{quote_identifier(table.name, dialect)}"
    return quote_identifier(column, dialect), source, "text" if dialect == "postgres" else "char"


def _split(rows: Sequence[Sequence[Any]]) -> tuple[list[str], int]:
    return [str(value) for value, _ in rows], int(rows[0][1]) if rows else 0


class PostgresValueReader:
    """Reads values in short read-only transactions. A slow column yields nothing, not an error."""

    def __init__(self, connection: psycopg.Connection) -> None:
        self._connection = connection

    def first_values(self, table: TableRef, column: str, limit: int) -> list[str]:
        return [value for (value,) in self._run(_first_query(table, column, limit, "postgres"))]

    def distinct_values(
        self, table: TableRef, column: str, limit: int, sample_rows: int
    ) -> tuple[list[str], int]:
        return _split(self._run(_distinct_query(table, column, limit, sample_rows, "postgres")))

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
            return []


class MySQLValueReader:
    """The same for MySQL, where the time limit is a hint on the statement."""

    def __init__(self, connection: pymysql.Connection) -> None:
        self._connection = connection

    def first_values(self, table: TableRef, column: str, limit: int) -> list[str]:
        return [value for (value,) in self._run(_first_query(table, column, limit, "mysql"))]

    def distinct_values(
        self, table: TableRef, column: str, limit: int, sample_rows: int
    ) -> tuple[list[str], int]:
        return _split(self._run(_distinct_query(table, column, limit, sample_rows, "mysql")))

    def _run(self, query: str) -> Sequence[tuple[Any, ...]]:
        hint = f"select /*+ MAX_EXECUTION_TIME({SAMPLE_TIMEOUT_MS}) */"
        self._connection.rollback()
        with self._connection.cursor() as cursor:
            try:
                cursor.execute("start transaction read only")
                cursor.execute(query.replace("select", hint, 1))
                return cursor.fetchall()
            except pymysql.err.OperationalError as error:
                if error.args[0] in MYSQL_TIMEOUT_ERRORS:
                    return ()
                raise
            finally:
                self._connection.rollback()
