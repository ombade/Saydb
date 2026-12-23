"""A schema read once in the executor and replayed in the pipeline worker.

The executor is the only process that reaches a customer database, but ingestion runs in the
pipeline worker, which has the platform database and the model. So the executor reads the
tables, and answers the value and overlap reads that ingestion is going to make, ahead of time:
it runs the same `profile_columns` and `infer_relationships` with readers that record each
answer. The pipeline worker then runs the SDK's `ingest()` unchanged on a `SnapshotSource` that
replays them.

Only tables whose structure is new are profiled; the others are taken from the store and read
nothing. Personal-data columns are never read, because `profile_columns` doesn't ask for them.
"""

import json
from collections.abc import Collection, Iterable

from dbsay.adapters.base import Source
from dbsay.errors import QueryFailed
from dbsay.ingestion.hashing import structural_hash
from dbsay.ingestion.relationships import OverlapReader, infer_relationships
from dbsay.ingestion.sampling import ValueReader, profile_columns
from dbsay.models import RawTable, TableRef
from pydantic import BaseModel, ConfigDict, Field

NOT_RECORDED = "this read wasn't part of the schema snapshot"


class Snapshot(BaseModel):
    """What the executor read. Keys are JSON lists of a read's arguments."""

    model_config = ConfigDict(frozen=True)

    tables: tuple[RawTable, ...]
    first_values: dict[str, list[str]] = Field(default_factory=dict)
    distinct_values: dict[str, tuple[list[str], int]] = Field(default_factory=dict)
    failed_reads: dict[str, str] = Field(default_factory=dict)  # key -> scrubbed message
    overlaps: dict[str, tuple[int, int]] = Field(default_factory=dict)


class SnapshotOptions(BaseModel):
    """The ingestion settings that decide which reads are made. Same names as IngestionOptions."""

    model_config = ConfigDict(frozen=True)

    sample_values: bool = True
    max_distinct: int = 25
    sample_rows: int = 10_000


def record_snapshot(
    source: Source, known: Collection[tuple[str, str]], options: SnapshotOptions
) -> Snapshot:
    """Read the tables and make every value and overlap read that ingestion will ask for.

    `known` holds (table name, structural hash) of tables the store already has. A table whose
    values can't be read is recorded as failing, the way ingestion would see it.
    """
    raw = list(source.tables())
    values = _RecordingValues(source.values)
    if options.sample_values:
        for table in _new_tables(raw, known):
            try:
                profile_columns(
                    table,
                    values,
                    max_distinct=options.max_distinct,
                    sample_rows=options.sample_rows,
                )
            except QueryFailed:
                continue  # recorded; the replay raises the same error at the same read
    overlaps = _RecordingOverlaps(source.overlaps)
    infer_relationships(raw, overlaps)
    return Snapshot(
        tables=tuple(raw),
        first_values=values.first,
        distinct_values=values.distinct,
        failed_reads=values.failed,
        overlaps=overlaps.recorded,
    )


class SnapshotSource:
    """A Source that answers from a Snapshot. A read that wasn't recorded fails like a refused
    query, so ingestion keeps that table without values instead of guessing."""

    def __init__(self, snapshot: Snapshot) -> None:
        self._snapshot = snapshot

    def tables(self) -> Iterable[RawTable]:
        return self._snapshot.tables

    @property
    def values(self) -> ValueReader:
        return _ReplayValues(self._snapshot)

    @property
    def overlaps(self) -> OverlapReader:
        return _ReplayOverlaps(self._snapshot)


def _new_tables(raw: list[RawTable], known: Collection[tuple[str, str]]) -> list[RawTable]:
    return [table for table in raw if (str(table.ref), structural_hash(table)) not in known]


def _key(table: TableRef, *rest: object) -> str:
    return json.dumps([table.schema_, table.name, *rest])


class _RecordingValues:
    def __init__(self, reader: ValueReader) -> None:
        self._reader = reader
        self.first: dict[str, list[str]] = {}
        self.distinct: dict[str, tuple[list[str], int]] = {}
        self.failed: dict[str, str] = {}

    def first_values(self, table: TableRef, column: str, limit: int) -> list[str]:
        key = _key(table, "first", column, limit)
        try:
            found = self._reader.first_values(table, column, limit)
        except QueryFailed as error:
            self.failed[key] = error.message
            raise
        self.first[key] = found
        return found

    def distinct_values(
        self, table: TableRef, column: str, limit: int, sample_rows: int
    ) -> tuple[list[str], int]:
        key = _key(table, "distinct", column, limit, sample_rows)
        try:
            found = self._reader.distinct_values(table, column, limit, sample_rows)
        except QueryFailed as error:
            self.failed[key] = error.message
            raise
        self.distinct[key] = found
        return found


class _ReplayValues:
    def __init__(self, snapshot: Snapshot) -> None:
        self._snapshot = snapshot

    def first_values(self, table: TableRef, column: str, limit: int) -> list[str]:
        key = _key(table, "first", column, limit)
        self._raise_if_failed(key)
        if key not in self._snapshot.first_values:
            raise QueryFailed(NOT_RECORDED)
        return list(self._snapshot.first_values[key])

    def distinct_values(
        self, table: TableRef, column: str, limit: int, sample_rows: int
    ) -> tuple[list[str], int]:
        key = _key(table, "distinct", column, limit, sample_rows)
        self._raise_if_failed(key)
        if key not in self._snapshot.distinct_values:
            raise QueryFailed(NOT_RECORDED)
        values, rows = self._snapshot.distinct_values[key]
        return list(values), rows

    def _raise_if_failed(self, key: str) -> None:
        message = self._snapshot.failed_reads.get(key)
        if message is not None:
            raise QueryFailed(message)


class _RecordingOverlaps:
    def __init__(self, reader: OverlapReader) -> None:
        self._reader = reader
        self.recorded: dict[str, tuple[int, int]] = {}

    def count_overlap(
        self, source: TableRef, column: str, target: TableRef, target_column: str
    ) -> tuple[int, int]:
        found = self._reader.count_overlap(source, column, target, target_column)
        self.recorded[_key(source, column, target.schema_, target.name, target_column)] = found
        return found


class _ReplayOverlaps:
    def __init__(self, snapshot: Snapshot) -> None:
        self._snapshot = snapshot

    def count_overlap(
        self, source: TableRef, column: str, target: TableRef, target_column: str
    ) -> tuple[int, int]:
        key = _key(source, column, target.schema_, target.name, target_column)
        return self._snapshot.overlaps.get(key, (0, 0))  # (0, 0) says nothing either way
