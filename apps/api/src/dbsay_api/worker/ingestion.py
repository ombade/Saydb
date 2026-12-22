"""The ingestion job of the pipeline worker: the executor reads, the SDK's `ingest()` does the
rest here, where the platform database and the model are."""

from collections.abc import Mapping
from typing import Any

from dbsay.embeddings.base import Embedder
from dbsay.ingestion.pipeline import IngestionOptions, Progress, ingest
from dbsay.jobs.base import JobControl
from dbsay.llm.base import LLMClient
from redis import Redis
from sqlalchemy import Engine

from dbsay_api.credentials import load_sealed_connection
from dbsay_api.platform_db import tenant_transaction
from dbsay_api.store import PostgresStateStore
from dbsay_api.worker.celery_app import DbSayCelery
from dbsay_api.worker.remote import RemoteAdapter
from dbsay_api.worker.snapshot import SnapshotOptions, SnapshotSource

INGEST = "ingest"


class Ingestion:
    """A job handler. The payload names `tenant_id` and `connection_id`, and may list `schemas`.

    Without `llm`, tables get no descriptions, as in the SDK.
    """

    def __init__(
        self,
        app: DbSayCelery,
        engine: Engine,
        redis: Redis,
        embedder: Embedder,
        *,
        llm: LLMClient | None = None,
        model: str | None = None,
        options: IngestionOptions | None = None,
    ) -> None:
        self._app = app
        self._engine = engine
        self._redis = redis
        self._embedder = embedder
        self._llm = llm
        self._model = model
        self._options = options or IngestionOptions()

    def __call__(self, payload: Mapping[str, Any], control: JobControl) -> str:
        tenant_id = str(payload["tenant_id"])
        connection_id = str(payload["connection_id"])
        schemas = payload.get("schemas")
        with tenant_transaction(self._engine, tenant_id) as connection:
            sealed = load_sealed_connection(connection, tenant_id, connection_id)
        store = PostgresStateStore(self._engine, tenant_id)
        remote = RemoteAdapter(self._app, self._redis, sealed)
        snapshot = remote.snapshot(
            list(schemas) if schemas else None,
            store.known_tables(connection_id).keys(),
            SnapshotOptions(
                sample_values=self._options.sample_values,
                max_distinct=self._options.max_distinct,
                sample_rows=self._options.sample_rows,
            ),
        )

        def report(progress: Progress) -> None:
            message = progress.stage + (f": {progress.current}" if progress.current else "")
            control.report(progress.done, progress.total, message, progress.failed)

        result = ingest(
            SnapshotSource(snapshot),
            store,
            self._embedder,
            connection_id,
            llm=self._llm,
            model=self._model,
            options=self._options,
            on_progress=report,
            should_stop=control.should_stop,
        )
        return (
            f"{len(snapshot.tables)} tables, {result.declared + result.inferred} relationships,"
            f" {result.failed} read without values"
        )
