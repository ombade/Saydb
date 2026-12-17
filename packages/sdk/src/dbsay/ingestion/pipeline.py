"""Ingestion: read a schema, find its links, describe it and index it (LLD 8.1).

The order differs from a table-by-table run. All tables are read first, because the links between
them belong in the descriptions and in the search text. Work that cost something is saved as soon
as it is done, and the next run starts from it.
"""

import logging
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from math import ceil
from typing import Protocol

import numpy as np
import psycopg
import pymysql

from dbsay.adapters.sql.introspect import introspect_mysql, introspect_postgres
from dbsay.embeddings.base import Embedder, Vectors
from dbsay.errors import GenerationFailed, LLMUnavailable
from dbsay.ingestion.chunker import chunk_table
from dbsay.ingestion.describer import BATCH_TABLES, batches, describe, link_names
from dbsay.ingestion.hashing import structural_hash
from dbsay.ingestion.relationships import (
    MySQLOverlapReader,
    OverlapReader,
    PostgresOverlapReader,
    declared_relationships,
    infer_relationships,
)
from dbsay.ingestion.sampling import (
    MySQLValueReader,
    PostgresValueReader,
    ValueReader,
    profile_columns,
)
from dbsay.llm import LLMClient
from dbsay.models import Chunk, ColumnRecord, RawTable, Relationship, TableRecord
from dbsay.store.sqlite import SqliteStore

logger = logging.getLogger(__name__)

TOKENS_PER_CHARACTER = 0.3
PROMPT_TOKENS = 400  # the instructions and the reply's schema, in every call
REPLY_TOKENS_PER_TABLE = 90


class Source(Protocol):
    """The database to ingest. Reads go through the read credential only."""

    def tables(self) -> Iterable[RawTable]: ...

    @property
    def values(self) -> ValueReader: ...

    @property
    def overlaps(self) -> OverlapReader: ...


class PostgresSource:
    def __init__(self, connection: psycopg.Connection, schemas: list[str] | None = None) -> None:
        self._connection = connection
        self._schemas = schemas
        self.values = PostgresValueReader(connection)
        self.overlaps = PostgresOverlapReader(connection)

    def tables(self) -> Iterable[RawTable]:
        return introspect_postgres(self._connection, self._schemas)


class MySQLSource:
    def __init__(self, connection: pymysql.Connection, databases: list[str]) -> None:
        self._connection = connection
        self._databases = databases
        self.values = MySQLValueReader(connection)
        self.overlaps = MySQLOverlapReader(connection)

    def tables(self) -> Iterable[RawTable]:
        tables = list(introspect_mysql(self._connection, self._databases))
        self._connection.rollback()  # the readers start their own read-only transactions
        return tables


@dataclass(frozen=True)
class Estimate:
    """What describing the tables will cost, shown before any call is made."""

    tables: int
    unchanged: int
    to_describe: int
    llm_calls: int
    tokens: int


@dataclass(frozen=True)
class IngestionReport:
    version_id: int
    estimate: Estimate
    declared: int
    inferred: int
    described: int = 0
    undescribed: int = 0
    embedded: int = 0
    problems: tuple[str, ...] = field(default=())


def ingest(
    source: Source,
    store: SqliteStore,
    embedder: Embedder,
    connection_id: str,
    *,
    llm: LLMClient | None = None,
    model: str | None = None,
    batch_tables: int = BATCH_TABLES,
    confirm: Callable[[Estimate], bool] = lambda _: True,
    on_progress: Callable[[int, int], None] = lambda _done, _total: None,
) -> IngestionReport:
    """Build a new version of the schema and make it the active one.

    Without `llm`, or if `confirm` says no, tables keep the descriptions they have and new ones get
    none. If the provider gives up halfway, the rest stay undescribed until the next run. The
    report says how many. A description takes about 75 output tokens, so lower `batch_tables` for a
    model with a small limit on those.
    """
    raw = list(source.tables())
    known = store.known_tables(connection_id)
    tables = [_record(table, known, source.values) for table in raw]
    links = [*declared_relationships(raw), *infer_relationships(raw, source.overlaps)]
    version = store.create_version(connection_id)
    store.save_tables(version, tables)
    store.save_relationships(version, links)

    pending = [table for table in tables if table.description_source == "none"]
    groups = list(batches(pending, link_names(links), batch_tables))
    estimate = _estimate(tables, pending, groups)
    report = IngestionReport(
        version,
        estimate,
        declared=sum(link.kind == "declared" for link in links),
        inferred=sum(link.kind == "inferred" for link in links),
    )
    if llm is not None and groups and confirm(estimate):
        tables, problems = _describe_all(tables, groups, llm, model, store, version, on_progress)
        report = replace(report, problems=problems)
    embedded = _index(tables, links, store, embedder, version)
    store.activate(version)
    missing = sum(table.description_source == "none" for table in tables)
    return replace(report, described=len(pending) - missing, undescribed=missing, embedded=embedded)


def _record(
    raw: RawTable, known: dict[tuple[str, str], TableRecord], reader: ValueReader
) -> TableRecord:
    digest = structural_hash(raw)
    earlier = known.get((str(raw.ref), digest))
    if earlier is not None:
        return earlier.model_copy(update={"row_estimate": raw.row_estimate})
    profiles = profile_columns(raw, reader)
    columns = []
    for column in raw.columns:
        profile = profiles[column.name]
        columns.append(
            ColumnRecord(
                name=column.name,
                data_type=column.data_type,
                nullable=column.nullable,
                comment=column.comment,
                pii=profile.pii,
                distinct_values=profile.distinct.values if profile.distinct else None,
                values_complete=profile.distinct.complete if profile.distinct else False,
            )
        )
    return TableRecord(
        ref=raw.ref,
        kind=raw.kind,
        columns=tuple(columns),
        primary_key=raw.primary_key,
        comment=raw.comment,
        row_estimate=raw.row_estimate,
        struct_hash=digest,
    )


def _estimate(
    tables: Sequence[TableRecord], pending: Sequence[TableRecord], groups: list[dict[str, str]]
) -> Estimate:
    characters = sum(len(text) for group in groups for text in group.values())
    tokens = characters * TOKENS_PER_CHARACTER + len(groups) * PROMPT_TOKENS
    return Estimate(
        tables=len(tables),
        unchanged=len(tables) - len(pending),
        to_describe=len(pending),
        llm_calls=len(groups),
        tokens=ceil(tokens + len(pending) * REPLY_TOKENS_PER_TABLE),
    )


def _describe_all(
    tables: list[TableRecord],
    groups: list[dict[str, str]],
    llm: LLMClient,
    model: str | None,
    store: SqliteStore,
    version: int,
    on_progress: Callable[[int, int], None],
) -> tuple[list[TableRecord], tuple[str, ...]]:
    by_name = {str(table.ref): table for table in tables}
    problems = []
    for number, group in enumerate(groups, start=1):
        try:
            found = describe(llm, group, model)
        except GenerationFailed as error:
            problems.append(f"{len(group)} tables from {next(iter(group))} on: {error.message}")
            continue
        except LLMUnavailable as error:
            problems.append(f"stopped at call {number} of {len(groups)}: {error.message}")
            break
        for item in found:
            record = by_name[item.table].model_copy(
                update={
                    "description": item.summary,
                    "grain": item.grain or None,
                    "terms": tuple(item.business_terms),
                    "description_source": "llm",
                }
            )
            by_name[item.table] = record
        store.save_tables(version, [by_name[item.table] for item in found])
        left_out = len(group) - len({item.table for item in found})
        if left_out:
            problems.append(f"call {number}: the model left out {left_out} of {len(group)} tables")
        on_progress(number, len(groups))
    for problem in problems:
        logger.warning("describing tables", extra={"problem": problem})
    return list(by_name.values()), tuple(problems)


def _index(
    tables: list[TableRecord],
    links: list[Relationship],
    store: SqliteStore,
    embedder: Embedder,
    version: int,
) -> int:
    by_source = defaultdict(list)
    for link in links:
        by_source[link.source].append(link)
    chunks = [chunk for table in tables for chunk in chunk_table(table, by_source[table.ref])]
    return save_with_vectors(store, embedder, version, chunks)


def save_with_vectors(
    store: SqliteStore, embedder: Embedder, version: int, chunks: list[Chunk]
) -> int:
    """Store the chunks, embedding only texts that are new. Return how many were."""
    vectors: dict[str, Vectors] = store.known_vectors(
        [chunk.text for chunk in chunks], embedder.model_name
    )
    new = [text for text in dict.fromkeys(chunk.text for chunk in chunks) if text not in vectors]
    vectors.update(zip(new, embedder.embed_documents(new), strict=True))
    if chunks:
        matrix = np.stack([vectors[chunk.text] for chunk in chunks])
        store.save_chunks(version, chunks, matrix, embedder.model_name)
    return len(new)
