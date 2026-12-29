"""Ingest a local sample database for the pipeline evals.

    python -m dbsay.evals.ingest pagila [--estimate-only] [--no-cache]

`dbsay.evals.ours` reads the result from .cache/state/<database>.sqlite, filed under the
database's name. A second run reuses every unchanged table, and with the cache it makes no
model calls at all.
"""

import argparse
import sys
from collections.abc import Callable
from functools import partial
from typing import get_args

import psycopg

from dbsay.adapters.base import DatabaseAdapter
from dbsay.adapters.sql.mysql import MySQLAdapter
from dbsay.adapters.sql.postgres import PostgresAdapter
from dbsay.embeddings.fastembed_impl import FastEmbedder
from dbsay.errors import LLMUnavailable
from dbsay.evals.local import (
    LLM_CACHE,
    Database,
    connect_mysql,
    connect_postgres,
    load_llm_config,
    load_settings,
    shop_adapter,
)
from dbsay.evals.ours import STATE
from dbsay.ingestion.pipeline import Estimate, IngestionOptions, IngestionReport, ingest
from dbsay.llm import CachedLLMClient, LLMClient, OpenAICompatClient
from dbsay.store.sqlite import SqliteStateStore

# The variant schemas the eval runner builds live next to these and must not be ingested.
SCHEMAS: dict[Database, list[str] | None] = {
    "pagila": ["public"],
    "sakila": ["sakila"],
    "scale": None,
    "shop": ["shop"],
}


def ingest_database(
    database: Database,
    *,
    cache: bool = True,
    confirm: Callable[[Estimate], bool] = lambda _: True,
) -> IngestionReport:
    """Ingest one sample database into the eval store.

    One description call at a time: the free Groq plan allows 8,000 tokens a minute, about two
    batches. Raises ValueError for an unknown database and LLMUnavailable if the provider gives up
    (with the cache, a second run carries on where the first stopped).
    """
    if database not in SCHEMAS:
        raise ValueError(f"no sample database {database!r}; pick one of {', '.join(SCHEMAS)}")
    settings = load_settings()
    adapter: DatabaseAdapter
    if database == "sakila":
        adapter = MySQLAdapter(partial(connect_mysql, settings))
    elif database == "shop":
        adapter = shop_adapter(settings)
    else:
        adapter = PostgresAdapter(partial(connect_postgres, settings, database))
    return _ingest(database, adapter, SCHEMAS[database], cache, confirm)


def ingest_copy(
    name: str, connect: Callable[[], psycopg.Connection], *, cache: bool = True
) -> IngestionReport:
    """Ingest a throwaway Postgres copy of Pagila, filed under `name`.

    Raises like ingest_database.
    """
    return _ingest(name, PostgresAdapter(connect), SCHEMAS["pagila"], cache, lambda _: True)


def _ingest(
    name: str,
    adapter: DatabaseAdapter,
    schemas: list[str] | None,
    cache: bool,
    confirm: Callable[[Estimate], bool],
) -> IngestionReport:
    llm_config = load_llm_config()
    client: LLMClient = OpenAICompatClient(llm_config)
    if cache:
        client = CachedLLMClient(client, LLM_CACHE)
    store = SqliteStateStore(STATE / f"{name}.sqlite")
    with adapter.source(schemas) as source:
        return ingest(
            source,
            store,
            FastEmbedder(),
            name,
            llm=client,
            model=llm_config.small_model,
            options=IngestionOptions(concurrency=1),
            confirm=confirm,
        )


def _describe(estimate: Estimate) -> str:
    return (
        f"{estimate.tables} tables, {estimate.unchanged} unchanged, "
        f"{estimate.to_describe} to describe in about {estimate.llm_calls} model calls "
        f"and {estimate.tokens:,} tokens"
    )


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m dbsay.evals.ingest", description=__doc__)
    parser.add_argument("database", choices=get_args(Database))
    parser.add_argument("--no-cache", action="store_true", help="don't reuse stored replies")
    parser.add_argument(
        "--estimate-only", action="store_true", help="print the estimate and stop before any call"
    )
    arguments = parser.parse_args()

    def confirm(estimate: Estimate) -> bool:
        sys.stdout.write(f"Estimate: {_describe(estimate)}\n")
        return not arguments.estimate_only

    try:
        report = ingest_database(arguments.database, cache=not arguments.no_cache, confirm=confirm)
    except LLMUnavailable as error:
        sys.stderr.write(
            f"Stopped: {error.message}. {error.hint or ''} "
            "Run it again with the cache to carry on.\n"
        )
        return 1
    sys.stdout.write(
        f"Version {report.version_id}: {report.described} described, "
        f"{report.undescribed} without a description, {report.embedded} chunks embedded, "
        f"{report.failed} without values, {report.declared} declared and "
        f"{report.inferred} inferred relationships.\n"
    )
    for problem in report.problems:
        sys.stdout.write(f"- {problem}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
