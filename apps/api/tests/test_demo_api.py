"""Demo mode on the platform database and Pagila: the sample is connected and read for each
workspace, other databases are refused, the limits per address hold, and a "try these" question
asked in two workspaces calls the model once."""

import dataclasses
import json
import os
import time
from collections.abc import Iterator
from itertools import count
from typing import Any

import pytest
from dbsay.config import LLMConfig
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.llm import FakeLLMClient, LLMResponse, ToolCall
from dbsay.llm.base import LLMClient
from dbsay.security.crypto import LocalKeyProvider
from dbsay_api.app import create_app
from dbsay_api.databases import LocalOpener
from dbsay_api.demo import MemoryCachedLLM
from dbsay_api.migrate import upgrade
from dbsay_api.platform_db import engine_for
from dbsay_api.services import Services
from dbsay_api.settings import ApiSettings
from dbsay_api.worker.ingestion import INGEST, Ingestion
from dbsay_api.worker.jobs import JobRunners
from fastapi.testclient import TestClient
from platform_urls import PlatformUrls
from pydantic import SecretStr
from sqlalchemy import Engine
from worker_support import local_egress, pagila_dsn

pytestmark = pytest.mark.integration

HEADERS = {"x-requested-with": "dbsay"}
KEYS = LocalKeyProvider(os.urandom(32))
MODEL = LLMConfig(base_url="https://llm.example/v1", api_key=SecretStr("unused"), model="scripted")
FILMS_PER_CATEGORY = (
    "select c.name, count(*) as films from category c"
    " join film_category fc on fc.category_id = c.category_id group by c.name order by c.name"
)
_people = count(17000)


@pytest.fixture(scope="module")
def engine(platform_database: PlatformUrls) -> Iterator[Engine]:
    upgrade(platform_database.owner)
    engine = engine_for(platform_database.app)
    yield engine
    engine.dispose()


def demo_services(engine: Engine, llm: LLMClient | None = None, **changes: Any) -> Services:
    """Ingestion runs without a model, so tables get no descriptions and only questions call
    `llm`. Each call gives fresh rate limits."""
    settings = ApiSettings.model_validate(
        {
            "jwt_secret": SecretStr("s" * 40),
            "test_login": True,
            "mode": "demo",
            "sample_read_dsn": SecretStr(pagila_dsn("read")),
            "sample_write_dsn": SecretStr(pagila_dsn("write")),
            "sample_schemas": ("public",),
            **changes,
        }
    )
    embedder = FakeEmbedder()
    databases = LocalOpener(KEYS, local_egress())
    return Services(
        settings=settings,
        engine=engine,
        keys=KEYS,
        databases=databases,
        jobs=JobRunners(engine, {INGEST: Ingestion(databases, engine, embedder)}, None),
        embedder=embedder,
        llm=llm,
        llm_config=MODEL if llm else None,
    )


def visitor(services: Services) -> TestClient:
    """A new person, so a new workspace."""
    client = TestClient(create_app(services=services), headers=HEADERS)
    person = next(_people)
    signed = client.post("/v1/auth/test-login", json={"github_id": person, "login": f"v{person}"})
    assert signed.status_code == 200, signed.text
    return client


def wait_for(client: TestClient, job_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 120
    while (job := client.get(f"/v1/jobs/{job_id}").json())["state"] in {"queued", "running"}:
        assert time.monotonic() < deadline
        time.sleep(0.1)
    return job


def connect_sample(client: TestClient) -> str:
    response = client.post("/v1/demo/sample")
    assert response.status_code == 201, response.text
    body = response.json()
    job = wait_for(client, body["latest_job"]["id"])
    assert job["state"] == "done", job["error"]
    return str(body["id"])


def ask(client: TestClient, connection: str, question: str) -> dict[str, Any]:
    events: dict[str, Any] = {}
    with client.stream(
        "POST", f"/v1/connections/{connection}/ask", json={"question": question}
    ) as response:
        assert response.status_code == 200, response.read()
        name = ""
        for line in response.iter_lines():
            if line.startswith("event: "):
                name = line.removeprefix("event: ")
            elif line.startswith("data: "):
                events[name] = json.loads(line.removeprefix("data: "))
    return events


def submit(sql: str) -> LLMResponse:
    arguments = json.dumps({"sql": sql, "explanation": "From the category and film tables."})
    return LLMResponse(tool_calls=(ToolCall(id="c1", name="submit_sql", arguments=arguments),))


def complete() -> str:
    return json.dumps({"status": "complete", "assumptions": []})


def test_a_workspace_gets_the_sample_connected_and_read(engine: Engine):
    client = visitor(demo_services(engine))

    response = client.post("/v1/demo/sample")

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "Pagila (sample)"
    assert body["status"] == "ready"
    assert body["writes_enabled"] is True
    assert body["write_policy"] == "self_confirmation"
    job = wait_for(client, body["latest_job"]["id"])
    assert job["state"] == "done"
    assert client.get(f"/v1/connections/{body['id']}").json()["active_version"]
    assert "pagila" not in json.dumps(body).replace("Pagila (sample)", "")


def test_asking_again_returns_the_same_sample_and_reads_it_once(engine: Engine):
    client = visitor(demo_services(engine))
    first = connect_sample(client)

    again = client.post("/v1/demo/sample")

    assert again.status_code == 200
    assert again.json()["id"] == first
    assert [c["id"] for c in client.get("/v1/connections").json()] == [first]


@pytest.mark.parametrize("path", ["/v1/connections", "/v1/connections/check"])
def test_the_demo_refuses_to_connect_another_database(engine: Engine, path: str):
    client = visitor(demo_services(engine))

    response = client.post(path, json={"name": "mine", "read_dsn": pagila_dsn("read")})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "permission_denied"
    assert client.get("/v1/connections").json() == []


def test_the_demo_connects_another_database_when_allowed(engine: Engine):
    client = visitor(demo_services(engine, allow_byodb=True))

    response = client.post("/v1/connections", json={"name": "mine", "read_dsn": pagila_dsn("read")})

    assert response.status_code == 201, response.text


def test_the_sample_is_offered_only_in_the_demo(engine: Engine):
    full = dataclasses.replace(
        demo_services(engine), settings=ApiSettings(jwt_secret=SecretStr("s" * 40), test_login=True)
    )
    client = visitor(full)

    response = client.post("/v1/demo/sample")

    assert response.status_code == 403
    assert client.get("/v1/connections").json() == []


def test_one_address_reads_the_sample_a_limited_number_of_times_a_day(engine: Engine):
    services = demo_services(engine, demo_samples_per_day_address=1)
    connect_sample(visitor(services))
    second = visitor(services)  # same address: every test client is "testclient"

    response = second.post("/v1/demo/sample")

    assert response.status_code == 429
    assert response.json()["error"]["code"] == "rate_limited"
    assert int(response.headers["retry-after"]) > 60 * 60
    assert second.get("/v1/connections").json() == []


def test_one_address_asks_a_limited_number_of_questions_a_day(engine: Engine):
    client = visitor(demo_services(engine, demo_questions_per_day_address=1))
    unknown = "00000000-0000-0000-0000-000000000000"
    first = client.post(f"/v1/connections/{unknown}/ask", json={"question": "How many films?"})
    # Counted although it fails (no model, no such connection): the limits come first.
    assert first.status_code != 429

    second = client.post(f"/v1/connections/{unknown}/ask", json={"question": "How many films?"})

    assert second.status_code == 429
    assert second.json()["error"]["code"] == "rate_limited"


def test_a_try_these_question_in_two_workspaces_calls_the_model_once(engine: Engine):
    # Replies for one question only: a second call would make the fake fail the test.
    model = FakeLLMClient([complete(), submit(FILMS_PER_CATEGORY)])
    services = demo_services(engine, llm=MemoryCachedLLM(model, entries=100))
    question = services.settings.try_these[0]
    answers = []
    for _ in range(2):
        client = visitor(services)
        answers.append(ask(client, connect_sample(client), question))

    assert len(model.requests) == 2
    for events in answers:
        assert "error" not in events, events.get("error")
        assert ["Action", 149] in events["rows"]["rows"]
