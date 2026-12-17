"""Collect declared foreign keys and infer the undeclared ones (LLD 8.4).

A guess starts from the column's name and is checked against the data. The check runs inside the
database and only two counts come back, so it is safe for any column, personal or not.
"""

import re
from collections import defaultdict
from collections.abc import Sequence
from typing import Protocol

import psycopg
import pymysql

from proto.guard.models import TableRef
from proto.ingest.models import Dialect, RawColumn, RawTable, Relationship
from proto.ingest.pii import words
from proto.ingest.sampling import MYSQL_TIMEOUT_ERRORS, SAMPLE_TIMEOUT_MS
from proto.quoting import quote_identifier

MIN_CONFIDENCE = 0.6

# How well a name fits a table. Another schema costs a little, so that it loses when the values fit
# both tables equally well and wins when they only fit the other one.
FULL_NAME_SCORE = 1.0
PARTIAL_NAME_SCORE = 0.75
OTHER_SCHEMA_FACTOR = 0.9
# Stands in for the overlap ratio when there is none: the check is off, timed out or the column is
# empty. A full name match stays above MIN_CONFIDENCE, even across schemas. A partial one doesn't.
UNCHECKED_RATIO = 0.7

MAX_CHECKED_ROWS = 50_000_000
OVERLAP_SAMPLE_ROWS = 10_000
OVERLAP_SAMPLE_VALUES = 200
MYSQL_MIXED_COLLATIONS = 1267

KEY_SUFFIXES = {"id", "fk", "key"}
TYPE_FAMILIES = {
    "integer": re.compile(r"(?:(?:tiny|small|medium|big)?int|integer)(?:\(\d+\))?(?: unsigned)?"),
    "text": re.compile(
        r"(?:(?:tiny|medium|long)?text|citext|bpchar|(?:var)?char|character(?: varying)?)"
        r"(?:\(\d+\))?"
    ),
}


class OverlapReader(Protocol):
    def count_overlap(
        self, source: TableRef, column: str, target: TableRef, target_column: str
    ) -> tuple[int, int]:
        """Return how many distinct values were checked and how many exist in the target.

        (0, 0) means the check says nothing: the column is empty or the query didn't finish.
        """
        ...


def declared_relationships(tables: Sequence[RawTable]) -> list[Relationship]:
    """Convert declared foreign keys. Those that point at a table not in `tables` are left out:
    the credential can't read it, or the user excluded its schema."""
    known = {table.ref for table in tables}
    return [
        Relationship(
            source=table.ref,
            source_columns=key.columns,
            target=key.target,
            target_columns=key.target_columns,
            kind="declared",
            cardinality="one_to_one" if table.has_key_within(key.columns) else "many_to_one",
        )
        for table in tables
        for key in table.foreign_keys
        if key.target in known
    ]


def infer_relationships(
    tables: Sequence[RawTable],
    reader: OverlapReader | None,
    *,
    min_confidence: float = MIN_CONFIDENCE,
    max_checked_rows: int = MAX_CHECKED_ROWS,
) -> list[Relationship]:
    """Guess undeclared foreign keys, at most one per column and none when two targets tie.

    Without a reader, or for a table estimated above `max_checked_rows`, the name alone decides and
    confidence is at most UNCHECKED_RATIO. Views are skipped: checking one runs its whole query.
    """
    targets = _Targets(tables)
    found = []
    for table in tables:
        if table.kind != "table":
            continue
        too_big = (table.row_estimate or 0) > max_checked_rows
        declared = {name for key in table.foreign_keys for name in key.columns}
        for column in table.columns:
            if column.name in declared or table.primary_key == (column.name,):
                continue
            candidates = targets.candidates(table, column)
            best = _best(table.ref, column.name, candidates, None if too_big else reader)
            if best is None or best[1] < min_confidence:
                continue
            target, confidence = best
            found.append(
                Relationship(
                    source=table.ref,
                    source_columns=(column.name,),
                    target=target.ref,
                    target_columns=target.primary_key,
                    kind="inferred",
                    confidence=confidence,
                    cardinality="one_to_one"
                    if table.has_key_within((column.name,))
                    else "many_to_one",
                )
            )
    return found


class _Targets:
    """Tables with a single-column primary key, indexed by the names a column could use."""

    def __init__(self, tables: Sequence[RawTable]) -> None:
        self._by_name: defaultdict[str, list[RawTable]] = defaultdict(list)
        self._by_ending: defaultdict[str, list[RawTable]] = defaultdict(list)
        self._by_key: defaultdict[str, list[RawTable]] = defaultdict(list)
        self._key_types: dict[TableRef, str] = {}
        for table in tables:
            types = {column.name: column.data_type for column in table.columns}
            if len(table.primary_key) != 1 or table.primary_key[0] not in types:
                continue
            key = table.primary_key[0]
            self._key_types[table.ref] = types[key]
            parts = words(table.ref.name)
            self._by_name["_".join(parts)].append(table)
            for start in range(1, len(parts)):
                self._by_ending["_".join(parts[start:])].append(table)
            if key.lower() != "id":  # says nothing about which table is meant
                self._by_key[key.lower()].append(table)

    def candidates(self, source: RawTable, column: RawColumn) -> list[tuple[RawTable, float]]:
        """Return possible targets and their name scores, best first."""
        scores: dict[TableRef, tuple[RawTable, float]] = {}

        def add(tables: list[RawTable], score: float) -> None:
            for table in tables:
                if table.ref not in scores and table.ref != source.ref:
                    same_schema = table.ref.schema_ == source.ref.schema_
                    scores[table.ref] = table, score * (1 if same_schema else OTHER_SCHEMA_FACTOR)

        names = _table_names(column.name)
        for name in names:
            add(self._by_name.get(name, []), FULL_NAME_SCORE)
        for name in names:
            add(self._by_ending.get(name, []), PARTIAL_NAME_SCORE)
        add(self._by_key.get(column.name.lower(), []), PARTIAL_NAME_SCORE)
        fitting = [
            (table, score)
            for table, score in scores.values()
            if _compatible(column.data_type, self._key_types[table.ref])
        ]
        return sorted(fitting, key=lambda candidate: -candidate[1])


def _table_names(column: str) -> list[str]:
    """Return the table names a key column may stand for: `category_id` gives category, categories.

    Empty when the name doesn't look like a key.
    """
    parts = words(column)
    if len(parts) > 1 and parts[-1] in KEY_SUFFIXES:
        noun = "_".join(parts[:-1])
    elif parts and len(parts[-1]) > 2 and parts[-1].endswith("id"):  # customerid
        noun = "_".join(parts).removesuffix("id")
    else:
        return []
    plurals = [noun + "s", noun + "es"]
    if noun.endswith("y"):
        plurals.append(noun[:-1] + "ies")
    return [noun, *plurals]


def _compatible(left: str, right: str) -> bool:
    left, right = left.lower(), right.lower()
    return left == right or any(
        family.fullmatch(left) and family.fullmatch(right) for family in TYPE_FAMILIES.values()
    )


def _best(
    source: TableRef,
    column: str,
    candidates: list[tuple[RawTable, float]],
    reader: OverlapReader | None,
) -> tuple[RawTable, float] | None:
    best: RawTable | None = None
    best_confidence = 0.0
    tied = False
    for target, score in candidates:
        if score < best_confidence:
            break  # sorted by score, and the overlap can only lower it
        checked, matched = (
            reader.count_overlap(source, column, target.ref, target.primary_key[0])
            if reader
            else (0, 0)
        )
        confidence = score * (matched / checked if checked else UNCHECKED_RATIO)
        if confidence > best_confidence:
            best, best_confidence, tied = target, confidence, False
        elif confidence == best_confidence:
            tied = True
    return None if best is None or tied else (best, best_confidence)


def _overlap_query(
    source: TableRef, column: str, target: TableRef, target_column: str, dialect: Dialect
) -> str:
    """Names come from the catalog and are quoted; limits are constants."""

    def quoted(*names: str) -> str:
        return ".".join(quote_identifier(name, dialect) for name in names)

    return (
        f"select count(*), count(t.{quoted(target_column)}) from"  # noqa: S608
        f" (select distinct v from (select {quoted(column)} as v"
        f" from {quoted(source.schema_, source.name)}"
        f" where {quoted(column)} is not null limit {OVERLAP_SAMPLE_ROWS}) r"
        f" limit {OVERLAP_SAMPLE_VALUES}) s"
        f" left join {quoted(target.schema_, target.name)} t on t.{quoted(target_column)} = s.v"
    )


class PostgresOverlapReader:
    """Counts in short read-only transactions. Rolls back whatever the connection had open."""

    def __init__(self, connection: psycopg.Connection) -> None:
        self._connection = connection

    def count_overlap(
        self, source: TableRef, column: str, target: TableRef, target_column: str
    ) -> tuple[int, int]:
        query = _overlap_query(source, column, target, target_column, "postgres")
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


class MySQLOverlapReader:
    """The same for MySQL, where the time limit is a hint on the statement."""

    def __init__(self, connection: pymysql.Connection) -> None:
        self._connection = connection

    def count_overlap(
        self, source: TableRef, column: str, target: TableRef, target_column: str
    ) -> tuple[int, int]:
        query = _overlap_query(source, column, target, target_column, "mysql")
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
