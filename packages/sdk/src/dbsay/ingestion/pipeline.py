"""Ingestion: read a schema, find its links, describe it and index it (LLD 8.1).

The order differs from a table-by-table run. All tables are read first, because the links between
them belong in the descriptions and in the search text. Work that cost something is saved as soon
as it is done, and the next run starts from it.
"""

import logging
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from math import ceil
from threading import Event
from typing import Literal

import numpy as np

from dbsay.adapters.base import Source
from dbsay.embeddings.base import Embedder, Vectors
from dbsay.errors import GenerationFailed, IngestionIncomplete, LLMUnavailable, QueryFailed
from dbsay.ingestion.chunker import chunk_table
from dbsay.ingestion.describer import BATCH_TABLES, Description, batches, describe, link_names
from dbsay.ingestion.hashing import structural_hash
from dbsay.ingestion.relationships import (
    declared_relationships,
    embedded_relationships,
    infer_relationships,
)
from dbsay.ingestion.sampling import ValueReader, profile_columns
from dbsay.jobs.base import Cancelled
from dbsay.llm import LLMClient
from dbsay.models import Chunk, ColumnRecord, RawTable, Relationship, TableRecord, TableRef
from dbsay.store.base import StateStore

logger = logging.getLogger(__name__)

TOKENS_PER_CHARACTER = 0.3
PROMPT_TOKENS = 400  # the instructions and the reply's schema, in every call
REPLY_TOKENS_PER_TABLE = 90


@dataclass(frozen=True)
class Estimate:
    """What describing the tables will cost, shown before any call is made."""

    tables: int
    unchanged: int
    to_describe: int
    llm_calls: int
    tokens: int


@dataclass(frozen=True)
class Progress:
    """`done` of `total` in the current stage. `failed` counts tables read without values."""

    stage: Literal["reading", "describing", "indexing", "done"]
    done: int
    total: int
    current: str | None = None
    failed: int = 0


@dataclass(frozen=True)
class IngestionReport:
    version_id: str
    estimate: Estimate
    declared: int
    inferred: int
    described: int = 0
    undescribed: int = 0
    embedded: int = 0
    failed: int = 0
    problems: tuple[str, ...] = field(default=())


@dataclass(frozen=True)
class IngestionOptions:
    """`concurrency` is how many description calls run at once."""

    batch_tables: int = BATCH_TABLES
    concurrency: int = 1
    sample_values: bool = True
    max_distinct: int = 25
    sample_rows: int = 10_000


def ingest(
    source: Source,
    store: StateStore,
    embedder: Embedder,
    connection_id: str,
    *,
    llm: LLMClient | None = None,
    model: str | None = None,
    options: IngestionOptions | None = None,
    confirm: Callable[[Estimate], bool] = lambda _: True,
    on_progress: Callable[[Progress], None] = lambda _: None,
    should_stop: Callable[[], bool] = lambda: False,
) -> IngestionReport:
    """Build a new version of the schema and make it the active one.

    Each table is saved as soon as it is read, and each batch of descriptions as soon as it is
    back. A run that stops, by a crash or by `should_stop`, leaves them in the store, and the
    next run starts from there. A table whose values can't be read is kept without them and
    counted in `failed`.

    Without `llm`, or if `confirm` says no, tables keep the descriptions they have and new ones get
    none. If the provider gives up halfway, the rest stay undescribed until the next run. The
    report says how many. A description takes about 75 output tokens, so lower `batch_tables` for a
    model with a small limit on those. Raises Cancelled when `should_stop` says so.
    """
    options = options or IngestionOptions()
    raw = list(source.tables())
    known = store.known_tables(connection_id)
    version = store.create_version(connection_id)
    reader = source.values if options.sample_values else _NO_VALUES
    tables: list[TableRecord] = []
    problems: list[str] = []
    for number, table in enumerate(raw):
        _check(should_stop)
        on_progress(Progress("reading", number, len(raw), str(table.ref), len(problems)))
        record, problem = _record(table, known, reader, options)
        store.save_tables(version, [record])  # the checkpoint
        tables.append(record)
        problems += [problem] if problem else []
    failed = len(problems)
    links = [
        *declared_relationships(raw),
        *infer_relationships(raw, source.overlaps),
        *embedded_relationships(raw),
    ]
    links = keep_decisions(links, _earlier_links(store, connection_id), {t.ref for t in raw})
    store.save_relationships(version, links)

    pending = [table for table in tables if table.description_source == "none"]
    groups = list(batches(pending, link_names(links), options.batch_tables))
    estimate = _estimate(tables, pending, groups)
    if llm is not None and groups and confirm(estimate):
        tables, more = _describe_all(
            tables, groups, llm, model, store, version, options, on_progress, should_stop
        )
        problems += more
    _check(should_stop)
    on_progress(Progress("indexing", 0, len(tables), None, failed))
    embedded = _index(tables, links, store, embedder, version)
    store.activate(version)
    on_progress(Progress("done", len(tables), len(tables), None, failed))
    missing = sum(table.description_source == "none" for table in tables)
    for problem in problems:
        logger.warning("ingestion", extra={"problem": problem})
    return IngestionReport(
        version,
        estimate,
        declared=sum(link.kind == "declared" for link in links),
        inferred=sum(link.kind == "inferred" for link in links),
        described=len(pending) - missing,
        undescribed=missing,
        embedded=embedded,
        failed=failed,
        problems=tuple(problems),
    )


def keep_decisions(
    links: Sequence[Relationship], earlier: Sequence[Relationship], tables: set[TableRef]
) -> list[Relationship]:
    """Carry the user's decisions on inferred relationships into a new version.

    A removed one stays removed if it is inferred again. A confirmed one stays even if inference
    no longer finds it, as long as both tables still exist: the user knows something the values
    didn't show.
    """
    decided = {_link_key(link): link for link in earlier if link.confirmed is not None}
    kept = [
        link.model_copy(update={"confirmed": decided[_link_key(link)].confirmed})
        if link.kind == "inferred" and _link_key(link) in decided
        else link
        for link in links
    ]
    present = {_link_key(link) for link in kept}
    kept += [
        link
        for key, link in decided.items()
        if link.confirmed and key not in present and {link.source, link.target} <= tables
    ]
    return kept


def _link_key(link: Relationship) -> tuple[TableRef, tuple[str, ...], TableRef, tuple[str, ...]]:
    return (link.source, link.source_columns, link.target, link.target_columns)


def _earlier_links(store: StateStore, connection_id: str) -> list[Relationship]:
    active = store.active_version(connection_id)
    return store.relationships(active) if active else []


def estimate_before_reading(
    raw: Sequence[RawTable],
    known: Mapping[tuple[str, str], TableRecord],
    options: IngestionOptions | None = None,
) -> Estimate:
    """The estimate `ingest()` gives, made from table structures alone, before any value is read.

    `known` is `store.known_tables(connection_id)`. It comes out a little low when values are
    sampled or relationships inferred, because both make the prompts longer.
    """
    options = options or IngestionOptions()
    tables = [_record(table, known, _NO_VALUES, options)[0] for table in raw]
    pending = [table for table in tables if table.description_source == "none"]
    links = link_names(declared_relationships(raw))
    return _estimate(tables, pending, list(batches(pending, links, options.batch_tables)))


def _check(should_stop: Callable[[], bool]) -> None:
    if should_stop():
        raise Cancelled("ingestion was stopped; what it finished is kept for the next run")


class _NoValues:
    """For `sample_values` off: names decide about personal data, and no value is read."""

    def first_values(self, table: TableRef, column: str, limit: int) -> list[str]:
        return []

    def distinct_values(
        self, table: TableRef, column: str, limit: int, sample_rows: int
    ) -> tuple[list[str], int]:
        return [], 0


_NO_VALUES = _NoValues()


def _record(
    raw: RawTable,
    known: Mapping[tuple[str, str], TableRecord],
    reader: ValueReader,
    options: IngestionOptions,
) -> tuple[TableRecord, str | None]:
    digest = structural_hash(raw)
    earlier = known.get((str(raw.ref), digest))
    if earlier is not None:
        # Keys and indexes aren't part of the hash, so they are taken fresh every time.
        update = {
            "row_estimate": raw.row_estimate,
            "foreign_keys": raw.foreign_keys,
            "indexes": raw.indexes,
        }
        return earlier.model_copy(update=update), None
    problem = None
    try:
        profiles = profile_columns(
            raw, reader, max_distinct=options.max_distinct, sample_rows=options.sample_rows
        )
    except QueryFailed as error:
        # Names alone decide what is personal, and no values are kept.
        profiles = profile_columns(raw, _NO_VALUES)
        problem = f"{raw.ref}: its values couldn't be read ({error.message})"
    columns = []
    for column in raw.columns:
        profile = profiles[column.name]
        columns.append(
            ColumnRecord(
                name=column.name,
                data_type=column.data_type,
                nullable=column.nullable,
                default=column.default,
                comment=column.comment,
                presence=column.presence,
                pii=profile.pii,
                distinct_values=profile.distinct.values if profile.distinct else None,
                values_complete=profile.distinct.complete if profile.distinct else False,
            )
        )
    record = TableRecord(
        ref=raw.ref,
        kind=raw.kind,
        columns=tuple(columns),
        primary_key=raw.primary_key,
        comment=raw.comment,
        row_estimate=raw.row_estimate,
        struct_hash=digest,
        foreign_keys=raw.foreign_keys,
        indexes=raw.indexes,
    )
    return record, problem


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
    store: StateStore,
    version: str,
    options: IngestionOptions,
    on_progress: Callable[[Progress], None],
    should_stop: Callable[[], bool],
) -> tuple[list[TableRecord], list[str]]:
    by_name = {str(table.ref): table for table in tables}
    problems: dict[int, str] = {}
    unavailable = Event()

    def run(number: int, group: dict[str, str]) -> list[Description]:
        if unavailable.is_set() or should_stop():
            return []
        try:
            return describe(llm, group, model)
        except GenerationFailed as error:
            problems[number] = f"{len(group)} tables from {next(iter(group))} on: {error.message}"
        except LLMUnavailable as error:
            # The first one is reported; calls already running may fail the same way.
            if not unavailable.is_set():
                unavailable.set()
                problems[number] = f"stopped at call {number} of {len(groups)}: {error.message}"
        return []

    finished = 0
    with ThreadPoolExecutor(max(1, options.concurrency)) as pool:
        futures = {
            pool.submit(run, number, group): (number, group)
            for number, group in enumerate(groups, start=1)
        }
        for future in as_completed(futures):
            number, group = futures[future]
            found = future.result()
            for item in found:
                by_name[item.table] = by_name[item.table].model_copy(
                    update={
                        "description": item.summary,
                        "grain": item.grain or None,
                        "terms": tuple(item.business_terms),
                        "description_source": "llm",
                    }
                )
            store.save_tables(version, [by_name[item.table] for item in found])
            left_out = len(group) - len({item.table for item in found})
            if found and left_out:
                problems[number] = (
                    f"call {number}: the model left out {left_out} of {len(group)} tables"
                )
            finished += 1
            on_progress(Progress("describing", finished, len(groups), next(iter(group))))
    _check(should_stop)
    return list(by_name.values()), [problems[number] for number in sorted(problems)]


def _index(
    tables: list[TableRecord],
    links: list[Relationship],
    store: StateStore,
    embedder: Embedder,
    version: str,
) -> int:
    by_source = defaultdict(list)
    for link in links:
        by_source[link.source].append(link)
    chunks = [chunk for table in tables for chunk in chunk_table(table, by_source[table.ref])]
    return save_with_vectors(store, embedder, version, chunks)


def save_with_vectors(
    store: StateStore, embedder: Embedder, version: str, chunks: list[Chunk]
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


def ready_version(store: StateStore, connection_id: str) -> str:
    """Return the active version. Raises IngestionIncomplete, with progress, if there is none."""
    version = store.active_version(connection_id)
    if version is not None:
        return version
    job = store.latest_job(connection_id, "ingest")
    if job is None:
        raise IngestionIncomplete("this database hasn't been read yet", hint="Run ingest() first.")
    if job.active:
        raise IngestionIncomplete(
            f"this database is still being read: {job.message or 'starting'} ({job.progress:.0%})",
            hint="Ask again when ingestion has finished.",
        )
    raise IngestionIncomplete(
        f"the last ingestion ended as {job.state}: {job.error or job.message}",
        hint="Run ingest() again; it continues where it stopped.",
    )
