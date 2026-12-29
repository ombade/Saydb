"""The in-process job runner: states, progress, stopping, and jobs of a process that ended."""

import threading
import time
from collections.abc import Mapping
from typing import Any

import pytest
from dbsay.errors import QueryFailed
from dbsay.jobs.base import Cancelled, JobControl, JobStatus
from dbsay.jobs.inprocess import InProcessJobRunner
from dbsay.store.sqlite import SqliteStateStore

pytestmark = pytest.mark.unit


def counting(payload: Mapping[str, Any], control: JobControl) -> str:
    for number in range(3):
        control.report(number + 1, 3, f"step {number + 1}")
    return f"counted for {payload['connection_id']}"


def failing(payload: Mapping[str, Any], control: JobControl) -> str:
    raise QueryFailed("permission denied for table secret")


def crashing(payload: Mapping[str, Any], control: JobControl) -> str:
    raise RuntimeError("postgresql://reader:hunter2@db/shop")  # gitleaks:allow


@pytest.fixture
def store() -> SqliteStateStore:
    return SqliteStateStore(None)


def runner(store: SqliteStateStore, **handlers: Any) -> InProcessJobRunner:
    return InProcessJobRunner(store, handlers)


def test_a_job_reports_progress_and_ends_done(store: SqliteStateStore):
    jobs = runner(store, count=counting)
    job_id = jobs.submit("count", {"connection_id": "shop"})
    status = jobs.wait(job_id, 5)
    assert (status.state, status.done, status.total) == ("done", 3, 3)
    assert status.message == "counted for shop"
    assert status.progress == 1
    assert store.latest_job("shop", "count") == status


def test_a_failed_job_keeps_the_scrubbed_error_only(store: SqliteStateStore):
    jobs = runner(store, fail=failing, crash=crashing)
    failed = jobs.wait(jobs.submit("fail", {"connection_id": "shop"}), 5)
    assert (failed.state, failed.error) == (
        "failed",
        "query_failed: permission denied for table secret",
    )
    crashed = jobs.wait(jobs.submit("crash", {"connection_id": "shop"}), 5)
    assert (crashed.state, crashed.error) == ("failed", "unexpected RuntimeError")


def test_a_job_can_be_stopped(store: SqliteStateStore):
    started = threading.Event()

    def waiting(payload: Mapping[str, Any], control: JobControl) -> str:
        started.set()
        while not control.should_stop():
            threading.Event().wait(0.01)
        raise Cancelled("stopped after 2 of 9 tables")

    jobs = runner(store, wait=waiting)
    job_id = jobs.submit("wait", {"connection_id": "shop"})
    assert started.wait(5)
    assert jobs.status(job_id).state == "running"
    jobs.cancel(job_id)
    status = jobs.wait(job_id, 5)
    assert (status.state, status.message) == ("cancelled", "stopped after 2 of 9 tables")


def test_a_job_left_running_by_another_process_shows_as_failed(store: SqliteStateStore):
    release = threading.Event()

    def blocking(payload: Mapping[str, Any], control: JobControl) -> str:
        release.wait(5)
        return "late"

    first = runner(store, block=blocking)
    job_id = first.submit("block", {"connection_id": "shop"})
    later = runner(store, block=blocking)
    status = later.status(job_id)
    assert (status.state, status.error) == ("failed", "the process running it ended")
    release.set()
    first.shutdown()


def test_unknown_jobs_and_kinds_are_refused(store: SqliteStateStore):
    jobs = runner(store, count=counting)
    with pytest.raises(KeyError):
        jobs.status("missing")
    with pytest.raises(KeyError):
        jobs.submit("unknown", {"connection_id": "shop"})
    jobs.cancel("missing")  # nothing to stop, and no error


def test_a_job_that_ends_while_its_status_is_read_is_not_reported_as_failed():
    """status() reads the store and the running jobs. The job can finish between the two."""
    release = threading.Event()

    class SlowStore(SqliteStateStore):
        """Lets the job finish after its record was read and before the caller gets it."""

        def job(self, job_id: str) -> JobStatus | None:
            found = super().job(job_id)
            if threading.current_thread() is threading.main_thread() and not release.is_set():
                release.set()
                jobs.wait_until_gone(job_id)
            return found

    class Runner(InProcessJobRunner):
        def wait_until_gone(self, job_id: str) -> None:
            deadline = time.monotonic() + 5
            while job_id in self._running and time.monotonic() < deadline:
                time.sleep(0.01)

    def handler(payload: Mapping[str, Any], control: JobControl) -> str:
        release.wait(5)
        return "finished"

    jobs = Runner(SlowStore(None), {"work": handler})
    job_id = jobs.submit("work", {"connection_id": "shop"})
    assert jobs.status(job_id).state != "failed"
    assert jobs.status(job_id).state == "done"
    jobs.shutdown()
