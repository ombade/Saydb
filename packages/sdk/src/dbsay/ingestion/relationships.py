"""Collect declared foreign keys and infer the undeclared ones (LLD 8.4).

A guess starts from the column's name and is checked against the data. The check runs inside the
database and only two counts come back, so it is safe for any column, personal or not.
"""

import re
from collections import defaultdict
from collections.abc import Sequence
from typing import Protocol

from dbsay.ingestion.pii import words
from dbsay.models import RawColumn, RawTable, Relationship, SqlDialect, TableRef
from dbsay.quoting import quote_identifier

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

# MongoDB. The server makes these ids unique, so finding them elsewhere is evidence without a name.
# A DBRef says which collection it means.
TELLING_TYPES = {"objectId", "dbRef"}
VALUES_ONLY_SCORE = 0.9
# About a minute. A field is compared with one collection at a time.
MAX_VALUES_ONLY_CHECKS = 2_000

KEY_SUFFIXES = {"id", "fk", "key"}
TYPE_FAMILIES = {
    "integer": re.compile(
        r"(?:(?:tiny|small|medium|big)?int|integer|long)(?:\(\d+\))?(?: unsigned)?"
    ),
    "text": re.compile(
        r"(?:string|(?:tiny|medium|long)?text|citext|bpchar|(?:var)?char|character(?: varying)?)"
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


def embedded_relationships(tables: Sequence[RawTable]) -> list[Relationship]:
    """The sub-documents and arrays of sub-documents inside each MongoDB collection."""
    return [
        Relationship(
            source=table.ref,
            source_columns=("_id",),
            target=table.ref,
            target_columns=(column.name,),
            kind="embedded",
            cardinality="one_to_many" if "[]" in column.name else "one_to_one",
        )
        for table in tables
        if _is_documents(table)
        for column in table.columns
        if "object" in column.data_type.split(" | ")
    ]


def _is_documents(table: RawTable) -> bool:
    return table.kind in ("collection", "timeseries")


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

    An ObjectId or a DBRef in MongoDB is also compared with collections its name doesn't fit
    (`reviews.userId` holds ids of customers). There the values alone decide.
    """
    targets = _Targets(tables)
    checks_left = MAX_VALUES_ONLY_CHECKS
    found = []
    for table in tables:
        if table.kind != "table" and not _is_documents(table):
            continue
        too_big = (table.row_estimate or 0) > max_checked_rows
        declared = {name for key in table.foreign_keys for name in key.columns}
        for column in table.columns:
            if column.name in declared or table.primary_key == (column.name,):
                continue
            usable = None if too_big else reader
            best = _best(table.ref, column.name, targets.candidates(table, column), usable)
            if (best is None or best[1] < min_confidence) and usable:
                others = targets.by_values(table, column)[:checks_left]
                best, checked = _first_by_values(
                    table.ref, column.name, others, usable, min_confidence
                )
                checks_left -= checked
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
        self._collections = [table for table in tables if table.kind == "collection"]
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
            if key.lower() not in ("id", "_id"):  # says nothing about which table is meant
                self._by_key[key.lower()].append(table)

    def candidates(self, source: RawTable, column: RawColumn) -> list[tuple[RawTable, float]]:
        """Return possible targets and their name scores, best first."""
        scores: dict[TableRef, tuple[RawTable, float]] = {}

        def add(tables: list[RawTable], score: float) -> None:
            for table in tables:
                if table.ref not in scores and table.ref != source.ref:
                    same_schema = table.ref.schema_ == source.ref.schema_
                    scores[table.ref] = table, score * (1 if same_schema else OTHER_SCHEMA_FACTOR)

        name = _leaf(column.name) if _is_documents(source) else column.name
        names = _table_names(name)
        for name in names:
            add(self._by_name.get(name, []), FULL_NAME_SCORE)
        for name in names:
            add(self._by_ending.get(name, []), PARTIAL_NAME_SCORE)
        add(self._by_key.get(name.lower(), []), PARTIAL_NAME_SCORE)
        fitting = [
            (table, score)
            for table, score in scores.values()
            if _compatible(column.data_type, self._key_types[table.ref])
            # $lookup can't reach another database.
            and (not _is_documents(source) or table.ref.schema_ == source.ref.schema_)
        ]
        return sorted(fitting, key=lambda candidate: -candidate[1])

    def by_values(self, source: RawTable, column: RawColumn) -> list[RawTable]:
        """The collections an ObjectId or a DBRef could point at, whatever the field is called."""
        if not _is_documents(source) or column.data_type not in TELLING_TYPES:
            return []
        return [
            table
            for table in self._collections
            if table.ref != source.ref
            and table.ref.schema_ == source.ref.schema_
            and column.data_type in ("dbRef", self._key_types.get(table.ref))
        ]


def _leaf(path: str) -> str:
    """The name in a MongoDB path: `items[].product_id` gives product_id, `tag_ids[]` tag_id."""
    leaf = path.rpartition(".")[2]
    return re.sub(r"(?i)(id)s$", r"\1", leaf.removesuffix("[]")) if leaf.endswith("[]") else leaf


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


def _first_by_values(
    source: TableRef, column: str, targets: list[RawTable], reader: OverlapReader, least: float
) -> tuple[tuple[RawTable, float] | None, int]:
    """The first collection that holds most of the values, and how many were asked.

    Two collections can't hold the same ObjectIds by chance, so there is no need to look further.
    """
    for asked, target in enumerate(targets, start=1):
        checked, matched = reader.count_overlap(source, column, target.ref, target.primary_key[0])
        if not checked:
            return None, asked  # an empty field, or too slow to ask again
        confidence = VALUES_ONLY_SCORE * matched / checked
        if confidence >= least:
            return (target, confidence), asked
    return None, len(targets)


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


def overlap_query(
    source: TableRef, column: str, target: TableRef, target_column: str, dialect: SqlDialect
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
