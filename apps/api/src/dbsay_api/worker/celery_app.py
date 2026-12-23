"""The Celery app (LLD 15.1). Tasks are registered on the app a factory builds, and reach their
dependencies through it, so nothing lives at module level."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from celery import Celery
from dbsay.config import EgressConfig
from dbsay.jobs.base import JobControl
from dbsay.security.crypto import KeyProvider
from redis import Redis
from sqlalchemy import Engine

PIPELINE_QUEUE = "pipeline"
EXECUTOR_QUEUE = "executor"
RUN_JOB = "dbsay.pipeline.run_job"
RESULT_TTL_S = 300  # results only travel back to the caller; nobody reads them later

Handler = Callable[[Mapping[str, Any], JobControl], str]


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class WorkerContext:
    """What tasks need, set once when a worker starts. `engine` is the platform database.

    A pipeline worker gets `engine` and `handlers`; an executor gets `keys` and `egress` and no
    engine, because it must not reach the platform database.
    """

    redis: Redis
    engine: Engine | None = None
    handlers: Mapping[str, Handler] = field(default_factory=dict)
    clock: Callable[[], datetime] = utc_now
    keys: KeyProvider | None = None  # the executor's; pipeline workers don't get it
    egress: EgressConfig = field(default_factory=EgressConfig)


class DbSayCelery(Celery):  # type: ignore[misc]
    """A Celery app that carries its WorkerContext."""

    context: WorkerContext | None = None

    def require_context(self) -> WorkerContext:
        if self.context is None:
            raise RuntimeError("the worker started without its context; see dbsay_api.worker")
        return self.context


def make_celery(broker_url: str) -> DbSayCelery:
    """Build the app with JSON only: a pickled message from the queue could run code."""
    app = DbSayCelery("dbsay", broker=broker_url, backend=broker_url)
    app.conf.update(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        result_expires=RESULT_TTL_S,
        task_routes={
            "dbsay.pipeline.*": {"queue": PIPELINE_QUEUE},
            "dbsay.executor.*": {"queue": EXECUTOR_QUEUE},
        },
        # A job whose worker died is delivered again, and continues from its checkpoints.
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        broker_connection_retry_on_startup=True,
    )
    from dbsay_api.worker.executor import register_executor_tasks
    from dbsay_api.worker.jobs import register_job_tasks

    register_job_tasks(app)
    register_executor_tasks(app)
    return app
