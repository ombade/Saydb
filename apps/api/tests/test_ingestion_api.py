"""Starting ingestion with its estimate, following the job, and cancelling it, on Pagila."""

import os
import time
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from typing import Any

import pytest
from celery.contrib.testing.worker import start_worker
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.jobs.base import Cancelled, JobControl, JobStatus
from dbsay.llm import FakeLLMClient
from dbsay.security.crypto import LocalKeyProvider
from dbsay_api.app import create_app
from dbsay_api.databases import LocalOpener, RemoteOpener
from dbsay_api.migrate import upgrade
from dbsay_api.platform_db import engine_for, tenant_transaction
from dbsay_api.services import Services
from dbsay_api.settings import ApiSettings
from dbsay_api.store import PostgresStateStore
from dbsay_api.worker.celery_app import DbSayCelery, WorkerContext, make_celery
from dbsay_api.worker.ingestion import INGEST, Ingestion
from dbsay_api.worker.jobs import CeleryJobs, JobRunners
from fastapi.testclient import TestClient
from platform_urls import PlatformUrls
from pydantic import SecretStr
from redis import Redis
from sqlalchemy import Engine, text
from worker_support import local_egress, pagila_dsn, redis_url

pytestmark = pytest.mark.integration

HEADERS = {"x-requested-with": "dbsay"}
KEYS = LocalKeyProvider(os.urandom(32))
_people = iter(range(11000, 12000))


@pytest.fixture(scope="module")
def engine(platform_database: PlatformUrls) -> Iterator[Engine]:
    upgrade(platform_database.owner)
    engine = engine_for(platform_database.app)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def celery(engine: Engine) -> Iterator[DbSayCelery]:
    app = make_celery(redis_url())
    redis = Redis.from_url(redis_url())
    ingestion = Ingestion(RemoteOpener(app, redis), engine, FakeEmbedder())
    app.context = WorkerContext(
        redis=redis, engine=engine, handlers={INGEST: ingestion}, keys=KEYS, egress=local_egress()
    )
    with start_worker(
        app,
        queues=["pipeline", "executor"],
        pool="threads",
        concurrency=4,
        perform_ping_check=False,
        loglevel="WARNING",
    ):
        yield app


def on_celery(engine: Engine, celery: DbSayCelery) -> Services:
    redis = Redis.from_url(redis_url())
    return Services(
        settings=ApiSettings(jwt_secret=SecretStr("s" * 40), test_login=True),
        engine=engine,
        keys=KEYS,
        databases=RemoteOpener(celery, redis),
        jobs=JobRunners(engine, {}, CeleryJobs(celery, redis)),
    )


def in_process(engine: Engine, handler: Any, **extra: Any) -> Services:
    return Services(
        settings=ApiSettings(jwt_secret=SecretStr("s" * 40), test_login=True),
        engine=engine,
        keys=KEYS,
        databases=LocalOpener(KEYS, local_egress()),
        jobs=JobRunners(engine, {INGEST: handler}, None),
        **extra,
    )


def signed_in(services: Services) -> TestClient:
    client = TestClient(create_app(services=services), headers=HEADERS)
    person = next(_people)
    response = client.post("/v1/auth/test-login", json={"github_id": person, "login": f"p{person}"})
    assert response.status_code == 200, response.text
    return client


def add_pagila(client: TestClient) -> str:
    response = client.post(
        "/v1/connections", json={"name": "pagila", "read_dsn": pagila_dsn("read")}
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def follow(client: TestClient, job_id: str, timeout_s: float = 120) -> list[dict[str, Any]]:
    seen = []
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        job = client.get(f"/v1/jobs/{job_id}").json()
        seen.append(job)
        if job["state"] not in {"queued", "running"}:
            return seen
        time.sleep(0.1)
    raise AssertionError("the job didn't finish")


def test_the_estimate_comes_first_and_starts_nothing(engine: Engine, celery: DbSayCelery):
    client = signed_in(on_celery(engine, celery))
    connection = add_pagila(client)

    response = client.post(f"/v1/connections/{connection}/ingest", json={"schemas": ["public"]})

    body = response.json()
    assert response.status_code == 200
    assert body["job"] is None
    assert body["describes"] is False  # no model is configured
    assert body["estimate"]["tables"] > 20
    assert body["estimate"]["unchanged"] == 0
    assert body["estimate"]["llm_calls"] == 0


def test_a_confirmed_ingestion_runs_to_the_end_with_progress(engine: Engine, celery: DbSayCelery):
    client = signed_in(on_celery(engine, celery))
    connection = add_pagila(client)

    started = client.post(
        f"/v1/connections/{connection}/ingest", json={"schemas": ["public"], "confirm": True}
    )
    seen = follow(client, started.json()["job"]["id"])

    assert started.status_code == 202
    assert seen[-1]["state"] == "done", seen[-1]["error"]
    assert seen[-1]["progress"] == 1.0
    assert "tables" in seen[-1]["message"]
    # Progress is per stage: it starts again at 0 when reading ends and indexing begins.
    reading = [job for job in seen if job["message"].startswith("reading")]
    assert any(0 < job["progress"] < 1 for job in reading)
    assert seen[-1]["done"] == seen[-1]["total"] > 0
    shown = client.get(f"/v1/connections/{connection}").json()
    assert shown["active_version"] is not None
    listed = next(item for item in client.get("/v1/connections").json() if item["id"] == connection)
    assert listed["active_version"] == shown["active_version"]
    assert shown["latest_job"]["id"] == started.json()["job"]["id"]
    assert shown["latest_job"]["state"] == "done"
    again = client.post(f"/v1/connections/{connection}/ingest", json={"schemas": ["public"]})
    estimate = again.json()["estimate"]
    # Without a model nothing was described, so every table still waits for a description.
    assert estimate["to_describe"] == estimate["tables"] > 20


def test_a_second_start_returns_the_job_that_is_running(engine: Engine, celery: DbSayCelery):
    client = signed_in(on_celery(engine, celery))
    connection = add_pagila(client)
    tenant = client.get("/v1/me").json()["tenant_id"]
    now = datetime.now(UTC)
    running = JobStatus(
        id="job-running",
        connection_id=connection,
        kind=INGEST,
        state="running",
        created_at=now,
        updated_at=now,
    )
    PostgresStateStore(engine, tenant).save_job(running)

    response = client.post(f"/v1/connections/{connection}/ingest", json={"confirm": True})

    assert response.json()["job"]["id"] == "job-running"


def waiting(payload: Mapping[str, Any], control: JobControl) -> str:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if control.should_stop():
            raise Cancelled("stopped as asked")
        time.sleep(0.05)
    return "never stopped"


def test_an_admin_cancels_a_running_job(engine: Engine):
    client = signed_in(in_process(engine, waiting))
    connection = add_pagila(client)
    job = client.post(f"/v1/connections/{connection}/ingest", json={"confirm": True}).json()["job"]

    cancelled = client.post(f"/v1/jobs/{job['id']}/cancel")
    seen = follow(client, job["id"])

    assert cancelled.status_code == 200
    assert seen[-1]["state"] == "cancelled"


def test_an_analyst_follows_jobs_but_can_not_start_or_cancel_them(engine: Engine):
    services = in_process(engine, waiting)
    client = signed_in(services)
    connection = add_pagila(client)
    job = client.post(f"/v1/connections/{connection}/ingest", json={"confirm": True}).json()["job"]
    me = client.get("/v1/me").json()
    with tenant_transaction(engine, me["tenant_id"]) as transaction:
        transaction.execute(
            text("update memberships set role = 'analyst' where user_id = :user"),
            {"user": me["user_id"]},
        )

    assert client.get(f"/v1/jobs/{job['id']}").status_code == 200
    assert client.post(f"/v1/jobs/{job['id']}/cancel").status_code == 403
    assert client.post(f"/v1/connections/{connection}/ingest", json={}).status_code == 403
    assert services.jobs is not None
    services.jobs.for_tenant(me["tenant_id"]).cancel(job["id"])


def test_another_workspace_can_not_see_or_cancel_the_job(engine: Engine):
    services = in_process(engine, waiting)
    ana, ben = signed_in(services), signed_in(services)
    connection = add_pagila(ana)
    job = ana.post(f"/v1/connections/{connection}/ingest", json={"confirm": True}).json()["job"]

    assert ben.get(f"/v1/jobs/{job['id']}").status_code == 404
    assert ben.post(f"/v1/jobs/{job['id']}/cancel").status_code == 404
    assert ben.post(f"/v1/connections/{connection}/ingest", json={}).status_code == 404
    ana.post(f"/v1/jobs/{job['id']}/cancel")


def test_an_unknown_job_is_not_found(engine: Engine):
    response = signed_in(in_process(engine, waiting)).get("/v1/jobs/no-such-job")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_with_a_model_the_estimate_counts_calls_and_the_job_keeps_to_it(engine: Engine):
    model = FakeLLMClient([])  # any call would fail: the job must not make one
    ingestion = Ingestion(LocalOpener(KEYS, local_egress()), engine, FakeEmbedder(), llm=model)
    client = signed_in(in_process(engine, ingestion, llm=model))
    connection = add_pagila(client)

    estimate = client.post(
        f"/v1/connections/{connection}/ingest", json={"schemas": ["public"]}
    ).json()
    tenant = client.get("/v1/me").json()["tenant_id"]
    payload = {"tenant_id": tenant, "connection_id": connection, "schemas": ["public"]}
    message = ingestion({**payload, "confirmed_calls": 0}, NoControl())

    assert estimate["describes"] is True
    assert estimate["estimate"]["llm_calls"] > 0
    assert estimate["estimate"]["llm_calls_allowed"] >= estimate["estimate"]["llm_calls"]
    assert " 0 described" in message


class NoControl:
    def report(self, done: int, total: int, message: str = "", failed: int = 0) -> None:
        pass

    def should_stop(self) -> bool:
        return False
