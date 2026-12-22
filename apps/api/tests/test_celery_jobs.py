"""Jobs through Celery and Redis, on a real worker thread, with state in the Postgres store."""

import os
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from celery.contrib.testing.worker import start_worker
from dbsay.errors import QueryFailed
from dbsay.jobs.base import Cancelled, JobControl, JobStatus
from dbsay.jobs.inprocess import InProcessJobRunner
from dbsay_api.migrate import upgrade
from dbsay_api.platform_db import engine_for, tenant_transaction
from dbsay_api.store import PostgresStateStore
from dbsay_api.worker.celery_app import DbSayCelery, WorkerContext, make_celery
from dbsay_api.worker.jobs import CeleryJobRunner, CeleryJobs, JobRunners
from dotenv import dotenv_values
from platform_urls import PlatformUrls
from redis import Redis
from sqlalchemy import Engine, text

pytestmark = pytest.mark.integration

PLANTED = "postgresql://dbsay_read:hunter2@db.internal/pagila"  # gitleaks:allow


def counting(payload: Mapping[str, Any], control: JobControl) -> str:
    for step in range(3):
        control.report(step + 1, 3, f"step {step + 1}")
    return f"counted for {payload['connection_id']}"


def refused(payload: Mapping[str, Any], control: JobControl) -> str:
    raise QueryFailed('relation "film" does not exist')


def crashing(payload: Mapping[str, Any], control: JobControl) -> str:
    raise RuntimeError(f"could not connect to {PLANTED}")


def waiting(payload: Mapping[str, Any], control: JobControl) -> str:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if control.should_stop():
            raise Cancelled("stopped as asked")
        time.sleep(0.05)
    return "never stopped"


HANDLERS = {"count": counting, "refuse": refused, "crash": crashing, "wait": waiting}


def redis_url() -> str:
    values = {**dotenv_values(Path(__file__).parents[3] / ".env"), **os.environ}
    port = values.get("DBSAY_REDIS_PORT") or 56379
    return f"redis://:{values['DBSAY_REDIS_PASSWORD']}@127.0.0.1:{port}/0"


@pytest.fixture(scope="module")
def engine(platform_database: PlatformUrls) -> Iterator[Engine]:
    upgrade(platform_database.owner)
    engine = engine_for(platform_database.app)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def app(engine: Engine) -> Iterator[DbSayCelery]:
    app = make_celery(redis_url())
    app.context = WorkerContext(redis=Redis.from_url(redis_url()), engine=engine, handlers=HANDLERS)
    with start_worker(
        app, queues=["pipeline"], pool="solo", perform_ping_check=False, loglevel="WARNING"
    ):
        yield app


@pytest.fixture
def tenant(engine: Engine) -> str:
    tenant_id = str(uuid4())
    with tenant_transaction(engine, tenant_id) as connection:
        connection.execute(
            text("insert into tenants (id, name, wrapped_data_key) values (:id, 'test', '\\x00')"),
            {"id": tenant_id},
        )
    return tenant_id


def runner(app: DbSayCelery, engine: Engine, tenant: str) -> CeleryJobRunner:
    assert app.context is not None
    return CeleryJobRunner(app, PostgresStateStore(engine, tenant), tenant, app.context.redis)


def wait_until_ended(jobs: CeleryJobRunner, job_id: str, timeout_s: float = 30) -> JobStatus:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        status = jobs.status(job_id)
        if not status.active:
            return status
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} still {jobs.status(job_id).state}")


def test_a_job_runs_on_a_worker_and_reports_progress(app: DbSayCelery, engine: Engine, tenant: str):
    jobs = runner(app, engine, tenant)

    status = wait_until_ended(jobs, jobs.submit("count", {"connection_id": "pagila"}))

    assert status.state == "done"
    assert (status.done, status.total) == (3, 3)
    assert status.message == "counted for pagila"


def test_a_job_can_be_cancelled(app: DbSayCelery, engine: Engine, tenant: str):
    jobs = runner(app, engine, tenant)
    job_id = jobs.submit("wait", {"connection_id": "pagila"})
    while jobs.status(job_id).state == "queued":
        time.sleep(0.05)

    jobs.cancel(job_id)

    assert wait_until_ended(jobs, job_id).state == "cancelled"


def test_a_failed_job_keeps_the_error_code(app: DbSayCelery, engine: Engine, tenant: str):
    jobs = runner(app, engine, tenant)

    status = wait_until_ended(jobs, jobs.submit("refuse", {"connection_id": "pagila"}))

    assert status.state == "failed"
    assert status.error is not None
    assert status.error.startswith("query_failed:")


def test_an_unexpected_error_keeps_only_its_type(app: DbSayCelery, engine: Engine, tenant: str):
    jobs = runner(app, engine, tenant)

    status = wait_until_ended(jobs, jobs.submit("crash", {"connection_id": "pagila"}))

    assert status.error == "unexpected RuntimeError"


def test_a_job_of_an_unknown_kind_fails_cleanly(app: DbSayCelery, engine: Engine, tenant: str):
    jobs = runner(app, engine, tenant)

    status = wait_until_ended(jobs, jobs.submit("nothing", {"connection_id": "pagila"}))

    assert status.state == "failed"


def test_another_tenant_can_not_see_the_job(app: DbSayCelery, engine: Engine, tenant: str):
    job_id = runner(app, engine, tenant).submit("count", {"connection_id": "pagila"})
    other = str(uuid4())

    with pytest.raises(KeyError):
        runner(app, engine, other).status(job_id)


def test_without_celery_the_same_handler_runs_in_process(engine: Engine, tenant: str):
    runners = JobRunners(engine, HANDLERS, celery=None)
    jobs = runners.for_tenant(tenant)
    assert isinstance(jobs, InProcessJobRunner)

    status = jobs.wait(jobs.submit("count", {"connection_id": "pagila"}), timeout_s=10)

    assert status.state == "done"
    assert status.message == "counted for pagila"
    runners.shutdown()


def test_an_in_process_cancel_reaches_a_job_from_an_earlier_request(engine: Engine, tenant: str):
    runners = JobRunners(engine, HANDLERS, celery=None)
    job_id = runners.for_tenant(tenant).submit("wait", {"connection_id": "pagila"})

    runners.for_tenant(tenant).cancel(job_id)
    jobs = runners.for_tenant(tenant)
    assert isinstance(jobs, InProcessJobRunner)

    assert jobs.wait(job_id, timeout_s=10).state == "cancelled"
    runners.shutdown()


def test_with_celery_configured_jobs_go_to_the_queue(app: DbSayCelery, engine: Engine, tenant: str):
    redis = Redis.from_url(redis_url())
    runners = JobRunners(engine, HANDLERS, celery=CeleryJobs(app, redis))

    assert isinstance(runners.for_tenant(tenant), CeleryJobRunner)
