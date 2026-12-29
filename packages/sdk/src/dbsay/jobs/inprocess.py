"""Jobs on threads in this process, with their progress in the state store (LLD 6.5)."""

import logging
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from threading import Event, Lock
from typing import Any

from dbsay.errors import DbSayError
from dbsay.ids import new_id
from dbsay.jobs.base import Cancelled, JobControl, JobStatus
from dbsay.store.base import StateStore
from dbsay.store.sqlite import utc_now

logger = logging.getLogger(__name__)


class InProcessControl:
    """The JobControl of a job on a thread here: progress to the store, stop by an Event."""

    def __init__(self, runner: "InProcessJobRunner", job_id: str, stop: Event) -> None:
        self._runner = runner
        self._job_id = job_id
        self._stop = stop

    def report(self, done: int, total: int, message: str = "", failed: int = 0) -> None:
        self._runner._update(self._job_id, done=done, total=total, message=message, failed=failed)

    def should_stop(self) -> bool:
        return self._stop.is_set()


Handler = Callable[[Mapping[str, Any], JobControl], str]
"""Runs a job and returns its final message. Any runner can call it."""


class InProcessJobRunner:
    """Runs one job at a time by default. A job's handler returns its final message.

    A job that was running when its process ended shows as failed, because nothing in this
    process is running it. Running it again continues where it stopped, if the work allows.
    """

    def __init__(
        self,
        store: StateStore,
        handlers: Mapping[str, Handler],
        *,
        workers: int = 1,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._store = store
        self._handlers = dict(handlers)
        self._clock = clock
        self._pool = ThreadPoolExecutor(workers, thread_name_prefix="dbsay-job")
        self._lock = Lock()
        self._running: dict[str, tuple[Future[None], Event]] = {}

    def submit(self, kind: str, payload: Mapping[str, Any]) -> str:
        """Raises KeyError for a kind without a handler."""
        handler = self._handlers[kind]
        now = self._clock()
        job = JobStatus(
            id=new_id(),
            connection_id=str(payload["connection_id"]),
            kind=kind,
            created_at=now,
            updated_at=now,
        )
        self._store.save_job(job)
        stop = Event()
        with self._lock:
            future = self._pool.submit(self._run, job.id, handler, dict(payload), stop)
            self._running[job.id] = (future, stop)
        return job.id

    def status(self, job_id: str) -> JobStatus:
        # In this order: a job's last state is stored before it leaves `_running`. Read the other
        # way round, a job that ends in between looks like one whose process died.
        with self._lock:
            mine = job_id in self._running
        job = self._store.job(job_id)
        if job is None:
            raise KeyError(job_id)
        if job.active and not mine:
            return job.model_copy(
                update={"state": "failed", "error": "the process running it ended"}
            )
        return job

    def cancel(self, job_id: str) -> None:
        with self._lock:
            running = self._running.get(job_id)
        if running is not None:
            running[1].set()

    def wait(self, job_id: str, timeout_s: float | None = None) -> JobStatus:
        """Block until the job has ended. For scripts and tests."""
        with self._lock:
            running = self._running.get(job_id)
        if running is not None:
            running[0].result(timeout_s)
        return self.status(job_id)

    def shutdown(self) -> None:
        """Ask every job to stop, and wait for them."""
        with self._lock:
            for _, stop in self._running.values():
                stop.set()
        self._pool.shutdown(wait=True)

    def _run(self, job_id: str, handler: Handler, payload: dict[str, Any], stop: Event) -> None:
        try:
            self._update(job_id, state="running")
            message = handler(payload, InProcessControl(self, job_id, stop))
            self._update(job_id, state="done", message=message)
        except Cancelled as cancelled:
            self._update(job_id, state="cancelled", message=str(cancelled))
        except DbSayError as error:
            self._update(job_id, state="failed", error=f"{error.code}: {error.message}")
        except Exception as error:
            # The text of an unknown error may hold anything, so only its type is kept.
            logger.exception("job failed", extra={"job_id": job_id})
            self._update(job_id, state="failed", error=f"unexpected {type(error).__name__}")
        finally:
            with self._lock:
                self._running.pop(job_id, None)

    def _update(self, job_id: str, **changes: Any) -> None:  # noqa: ANN401 - JobStatus fields
        job = self._store.job(job_id)
        if job is not None:
            self._store.save_job(job.model_copy(update={**changes, "updated_at": self._clock()}))
