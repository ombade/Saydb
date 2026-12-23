"""Starting ingestion: the estimate first, then the job once the admin confirms it."""

from datetime import datetime
from typing import Annotated

from dbsay.ingestion.pipeline import IngestionOptions, estimate_before_reading
from dbsay.jobs.base import JobRunner, JobStatus
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from dbsay_api.audit import record_audit
from dbsay_api.auth.dependencies import Principal
from dbsay_api.connections.records import ConnectionOut, get_connection
from dbsay_api.credentials import load_sealed_connection
from dbsay_api.databases import DatabaseOpener, read_tables
from dbsay_api.platform_db import tenant_transaction
from dbsay_api.store import PostgresStateStore
from dbsay_api.worker.ingestion import INGEST, model_calls_allowed


class IngestRequest(BaseModel):
    """`confirm` false asks for the estimate only. `describe` false makes no model calls."""

    model_config = ConfigDict(extra="forbid")

    schemas: list[Annotated[str, Field(min_length=1, max_length=200)]] | None = Field(
        default=None, max_length=100
    )
    describe: bool = True
    confirm: bool = False


class EstimateOut(BaseModel):
    """`llm_calls` is what describing the new and changed tables takes; the job may spend up to
    `llm_calls_allowed`, because values read later make the prompts longer."""

    tables: int
    unchanged: int
    to_describe: int
    llm_calls: int
    llm_calls_allowed: int
    tokens: int


class JobOut(BaseModel):
    id: str
    connection_id: str
    kind: str
    state: str
    progress: float
    done: int
    total: int
    failed: int
    message: str
    error: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, job: JobStatus) -> "JobOut":
        return cls(**job.model_dump(), progress=job.progress)


class ConnectionDetail(ConnectionOut):
    """One connection, with its latest ingestion job so a page can show progress after a reload."""

    latest_job: JobOut | None = None


def connection_detail(engine: Engine, principal: Principal, connection_id: str) -> ConnectionDetail:
    """Raises NotFound."""
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        found = get_connection(connection, connection_id)
    job = PostgresStateStore(engine, principal.tenant_id).latest_job(found.id, INGEST)
    return ConnectionDetail(**found.model_dump(), latest_job=JobOut.of(job) if job else None)


class IngestOut(BaseModel):
    """`job` is None until the estimate is confirmed. `describes` says whether tables will get
    descriptions: it needs `describe` and a model configured for the API."""

    estimate: EstimateOut
    describes: bool
    job: JobOut | None = None


def start_ingestion(
    engine: Engine,
    databases: DatabaseOpener,
    jobs: JobRunner,
    principal: Principal,
    connection_id: str,
    request: IngestRequest,
    *,
    can_describe: bool,
) -> IngestOut:
    """Estimate from the table structures, which the executor reads without reading values.

    With `confirm`, start the job, unless one is already running for this connection: then that
    job is returned and no second one starts. Raises NotFound, EgressBlocked, ConnectionFailed.
    """
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        found = get_connection(connection, connection_id)
        sealed = load_sealed_connection(connection, principal.tenant_id, found.id)
    store = PostgresStateStore(engine, principal.tenant_id)
    adapter = databases.open(sealed)
    try:
        raw = read_tables(adapter, request.schemas)
    finally:
        adapter.close()
    describes = request.describe and can_describe
    estimate = estimate_before_reading(raw, store.known_tables(found.id), IngestionOptions())
    calls = estimate.llm_calls if describes else 0
    out = IngestOut(
        estimate=EstimateOut(
            tables=estimate.tables,
            unchanged=estimate.unchanged,
            to_describe=estimate.to_describe,
            llm_calls=calls,
            llm_calls_allowed=model_calls_allowed(calls),
            tokens=estimate.tokens if describes else 0,
        ),
        describes=describes,
    )
    if not request.confirm:
        return out
    running = store.latest_job(found.id, INGEST)
    if running is not None and running.active:
        return out.model_copy(update={"job": JobOut.of(running)})
    payload = {
        "tenant_id": principal.tenant_id,
        "connection_id": found.id,
        "schemas": request.schemas,
        "describe": describes,
        "confirmed_calls": calls,
    }
    job_id = jobs.submit(INGEST, payload)
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        details = {"job_id": job_id, "schemas": request.schemas, "llm_calls": calls}
        record_audit(connection, principal, "ingestion.started", found.id, details)
    return out.model_copy(update={"job": JobOut.of(jobs.status(job_id))})
