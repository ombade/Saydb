"""The ingestion job: the executor reads, the SDK's `ingest()` does the rest where the platform
database and the model are (the pipeline worker, or the API in a single-process setup)."""

from collections.abc import Mapping
from math import ceil
from typing import Any

from dbsay.embeddings.base import Embedder
from dbsay.ingestion.pipeline import Estimate, IngestionOptions, Progress, ingest
from dbsay.jobs.base import JobControl
from dbsay.llm.base import LLMClient
from sqlalchemy import Engine

from dbsay_api.credentials import load_sealed_connection
from dbsay_api.databases import DatabaseOpener, ingestion_source
from dbsay_api.platform_db import tenant_transaction
from dbsay_api.store import PostgresStateStore
from dbsay_api.worker.snapshot import SnapshotOptions

INGEST = "ingest"
# The estimate shown before reading comes out low (values and inferred relationships aren't
# known yet), so the job may spend this much more than was confirmed, and no more.
ESTIMATE_SLACK = 1.5


def model_calls_allowed(confirmed_calls: int) -> int:
    return ceil(confirmed_calls * ESTIMATE_SLACK)


class Ingestion:
    """A job handler. The payload names `tenant_id` and `connection_id`, and may give `schemas`,
    `describe` (default true) and `confirmed_calls`, the model calls the admin agreed to.

    Tables get descriptions only with `llm`, with `describe` on, and if the real estimate stays
    within `model_calls_allowed(confirmed_calls)`. Otherwise they are kept without new ones.
    """

    def __init__(
        self,
        databases: DatabaseOpener,
        engine: Engine,
        embedder: Embedder,
        *,
        llm: LLMClient | None = None,
        model: str | None = None,
        options: IngestionOptions | None = None,
    ) -> None:
        self._databases = databases
        self._engine = engine
        self._embedder = embedder
        self._llm = llm
        self._model = model
        self._options = options or IngestionOptions()

    def __call__(self, payload: Mapping[str, Any], control: JobControl) -> str:
        tenant_id = str(payload["tenant_id"])
        connection_id = str(payload["connection_id"])
        schemas = list(payload["schemas"]) if payload.get("schemas") else None
        allowed = model_calls_allowed(int(payload.get("confirmed_calls", 0)))
        with tenant_transaction(self._engine, tenant_id) as connection:
            sealed = load_sealed_connection(connection, tenant_id, connection_id)
        store = PostgresStateStore(self._engine, tenant_id)
        adapter = self._databases.open(sealed)

        def report(progress: Progress) -> None:
            message = progress.stage + (f": {progress.current}" if progress.current else "")
            control.report(progress.done, progress.total, message, progress.failed)

        def within_budget(estimate: Estimate) -> bool:
            return estimate.llm_calls <= allowed

        try:
            source = ingestion_source(
                adapter, schemas, store.known_tables(connection_id).keys(), self._snapshot()
            )
            with source as opened:
                result = ingest(
                    opened,
                    store,
                    self._embedder,
                    connection_id,
                    llm=self._llm if payload.get("describe", True) else None,
                    model=self._model,
                    options=self._options,
                    confirm=within_budget,
                    on_progress=report,
                    should_stop=control.should_stop,
                )
        finally:
            adapter.close()
        return (
            f"{result.estimate.tables} tables, {result.described} described,"
            f" {result.undescribed} without a description,"
            f" {result.declared + result.inferred} relationships,"
            f" {result.failed} read without values"
        )

    def _snapshot(self) -> SnapshotOptions:
        return SnapshotOptions(
            sample_values=self._options.sample_values,
            max_distinct=self._options.max_distinct,
            sample_rows=self._options.sample_rows,
        )
