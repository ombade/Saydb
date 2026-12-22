"""Jobs on Celery: state and progress in the tenant's store, cancel requests in Redis."""

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from threading import Lock
from typing import Any

from celery import Task
from dbsay.errors import DbSayError
from dbsay.ids import new_id
from dbsay.jobs.base import Cancelled, JobRunner, JobStatus
from dbsay.jobs.inprocess import InProcessJobRunner
from dbsay.store.base import StateStore
from redis import Redis
from sqlalchemy import Engine

from dbsay_api.store import PostgresStateStore
from dbsay_api.worker.celery_app import RUN_JOB, DbSayCelery, Handler, WorkerContext, utc_now

logger = logging.getLogger(__name__)
CANCEL_TTL_S = 86_400


def cancel_key(job_id: str) -> str:
    return f"dbsay:job:{job_id}:cancel"


class CeleryJobRunner:
    """A JobRunner for one tenant. `submit` queues the job on `pipeline`; any worker runs it."""

    def __init__(self, app: DbSayCelery, store: StateStore, tenant_id: str, redis: Redis) -> None:
        self._app = app
        self._store = store
        self._tenant = tenant_id
        self._redis = redis

    def submit(self, kind: str, payload: Mapping[str, Any]) -> str:
        now = utc_now()
        job = JobStatus(
            id=new_id(),
            connection_id=str(payload["connection_id"]),
            kind=kind,
            created_at=now,
            updated_at=now,
        )
        self._store.save_job(job)
        self._app.send_task(RUN_JOB, args=[self._tenant, job.id, kind, dict(payload)])
        return job.id

    def status(self, job_id: str) -> JobStatus:
        job = self._store.job(job_id)
        if job is None:
            raise KeyError(job_id)
        return job

    def cancel(self, job_id: str) -> None:
        self._redis.set(cancel_key(job_id), "1", ex=CANCEL_TTL_S)


@dataclass(frozen=True)
class CeleryJobs:
    """The Celery app and Redis client the API sends jobs through."""

    app: DbSayCelery
    redis: Redis


class JobRunners:
    """Hands out a tenant's JobRunner: Celery when it is configured, else a thread pool here.

    The in-process runners are kept, one per tenant, because a cancel only reaches jobs that
    the same runner started. They are for development and the demo; their jobs die with the
    process.
    """

    def __init__(
        self, engine: Engine, handlers: Mapping[str, Handler], celery: CeleryJobs | None
    ) -> None:
        self._engine = engine
        self._handlers = dict(handlers)
        self._celery = celery
        self._in_process: dict[str, InProcessJobRunner] = {}
        self._lock = Lock()

    def for_tenant(self, tenant_id: str) -> JobRunner:
        store = PostgresStateStore(self._engine, tenant_id)
        if self._celery is not None:
            return CeleryJobRunner(self._celery.app, store, tenant_id, self._celery.redis)
        with self._lock:
            runner = self._in_process.get(tenant_id)
            if runner is None:
                runner = InProcessJobRunner(store, self._handlers)
                self._in_process[tenant_id] = runner
            return runner

    def shutdown(self) -> None:
        with self._lock:
            for runner in self._in_process.values():
                runner.shutdown()
            self._in_process.clear()


class CeleryControl:
    """The JobControl of a job on a worker."""

    def __init__(self, context: WorkerContext, store: StateStore, job_id: str) -> None:
        self._context = context
        self._store = store
        self._job_id = job_id

    def report(self, done: int, total: int, message: str = "", failed: int = 0) -> None:
        _update(
            self._context,
            self._store,
            self._job_id,
            done=done,
            total=total,
            message=message,
            failed=failed,
        )

    def should_stop(self) -> bool:
        return bool(self._context.redis.exists(cancel_key(self._job_id)))


def run_job(
    context: WorkerContext, tenant_id: str, job_id: str, kind: str, payload: dict[str, Any]
) -> None:
    """Run one job to its end, recording the outcome. Errors are kept by code, never by text."""
    if context.engine is None:
        raise RuntimeError("the pipeline worker has no platform database")
    store = PostgresStateStore(context.engine, tenant_id, context.clock)
    job = store.job(job_id)
    if job is None or not job.active:
        return  # delivered again after it finished, or it was removed
    handler: Handler | None = context.handlers.get(kind)
    if handler is None:
        _update(context, store, job_id, state="failed", error=f"no handler for jobs of kind {kind}")
        return
    try:
        _update(context, store, job_id, state="running")
        message = handler(payload, CeleryControl(context, store, job_id))
        _update(context, store, job_id, state="done", message=message)
    except Cancelled as cancelled:
        _update(context, store, job_id, state="cancelled", message=str(cancelled))
    except DbSayError as error:
        _update(context, store, job_id, state="failed", error=f"{error.code}: {error.message}")
    except Exception as error:
        # The type only: the text of an unexpected error may quote a DSN or a row.
        logger.error("job %s failed with %s", job_id, type(error).__name__)
        _update(context, store, job_id, state="failed", error=f"unexpected {type(error).__name__}")


def register_job_tasks(app: DbSayCelery) -> None:
    @app.task(name=RUN_JOB, bind=True, shared=False)  # type: ignore[untyped-decorator]
    def run_job_task(
        task: Task, tenant_id: str, job_id: str, kind: str, payload: dict[str, Any]
    ) -> None:
        owner = task.app
        assert isinstance(owner, DbSayCelery)  # noqa: S101 - registered on one
        run_job(owner.require_context(), tenant_id, job_id, kind, payload)


def _update(context: WorkerContext, store: StateStore, job_id: str, **changes: Any) -> None:  # noqa: ANN401 - JobStatus fields
    job = store.job(job_id)
    if job is not None:
        store.save_job(job.model_copy(update={**changes, "updated_at": context.clock()}))
