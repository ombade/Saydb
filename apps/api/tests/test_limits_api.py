"""Rate limits and the daily budget against Redis, the platform database and /ask. A small
throwaway database keeps ingestion quick; the model is scripted."""

import json
import os
import secrets
import time
from collections.abc import Iterator

import psycopg
import pytest
from dbsay.config import LLMConfig
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.evals.local import USERS, connect_postgres, load_settings
from dbsay.llm import FakeLLMClient, LLMResponse, ToolCall
from dbsay.security.crypto import LocalKeyProvider
from dbsay_api.app import create_app
from dbsay_api.databases import LocalOpener
from dbsay_api.limits import RedisBuckets
from dbsay_api.migrate import upgrade
from dbsay_api.platform_db import engine_for, tenant_transaction
from dbsay_api.services import Services
from dbsay_api.settings import ApiSettings
from dbsay_api.worker.ingestion import INGEST, Ingestion
from dbsay_api.worker.jobs import JobRunners
from fastapi.testclient import TestClient
from platform_urls import PlatformUrls
from pydantic import SecretStr
from redis import Redis
from sqlalchemy import Engine, text
from worker_support import local_egress, pagila_dsn, redis_url

pytestmark = pytest.mark.integration

HEADERS = {"x-requested-with": "dbsay"}
KEYS = LocalKeyProvider(os.urandom(32))
MODEL = LLMConfig(base_url="https://llm.example/v1", api_key=SecretStr("unused"), model="scripted")
SHOP = """
create schema shop;
create table shop.product (product_id int primary key, name text not null);
insert into shop.product values (1, 'lamp'), (2, 'desk');
grant usage on schema shop to dbsay_read;
grant select on shop.product to dbsay_read;
"""
COUNT = "select count(*) as products from shop.product"
NOWHERE = "/v1/connections/00000000-0000-0000-0000-000000000000/ask"
_people = iter(range(23000, 24000))


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture(scope="module")
def engine(platform_database: PlatformUrls) -> Iterator[Engine]:
    upgrade(platform_database.owner)
    engine = engine_for(platform_database.app)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def shop_database() -> Iterator[str]:
    name = f"dbsay_limits_{secrets.token_hex(6)}"
    settings = load_settings()
    with connect_postgres(settings, "pagila", "admin") as admin:
        admin.autocommit = True
        admin.execute(f"create database {name} template template0".encode())
    with psycopg.connect(
        host="127.0.0.1",
        port=settings.ports["pagila"],
        dbname=name,
        user=USERS["admin"],
        password=settings.passwords["admin"],
        autocommit=True,
    ) as admin:
        admin.execute(SHOP.encode())
    try:
        yield name
    finally:
        with connect_postgres(settings, "pagila", "admin") as admin:
            admin.autocommit = True
            admin.execute(f"drop database {name} with (force)".encode())


def services_with(engine: Engine, settings: ApiSettings, model: FakeLLMClient) -> Services:
    embedder = FakeEmbedder()
    databases = LocalOpener(KEYS, local_egress())
    return Services(
        settings=settings,
        engine=engine,
        keys=KEYS,
        databases=databases,
        jobs=JobRunners(engine, {INGEST: Ingestion(databases, engine, embedder)}, None),
        embedder=embedder,
        llm=model,
        llm_config=MODEL,
    )


def limited(**limits: int) -> ApiSettings:
    base = ApiSettings(jwt_secret=SecretStr("s" * 40), test_login=True)
    return base.model_copy(update=limits)


def sign_in(services: Services) -> TestClient:
    client = TestClient(create_app(services=services), headers=HEADERS)
    person = next(_people)
    client.post("/v1/auth/test-login", json={"github_id": person, "login": f"p{person}"})
    return client


def connect_shop(client: TestClient, database: str) -> str:
    created = client.post(
        "/v1/connections", json={"name": "shop", "read_dsn": pagila_dsn("read", database)}
    ).json()
    job = client.post(
        f"/v1/connections/{created['id']}/ingest", json={"schemas": ["shop"], "confirm": True}
    ).json()["job"]
    deadline = time.monotonic() + 60
    while client.get(f"/v1/jobs/{job['id']}").json()["state"] in {"queued", "running"}:
        assert time.monotonic() < deadline
        time.sleep(0.1)
    return str(created["id"])


def answers(count: int, tokens: int = 0) -> FakeLLMClient:
    """Scripted replies for `count` answered questions; each submit call reports `tokens`."""
    arguments = json.dumps({"sql": COUNT, "explanation": "Counts them."})
    submit = LLMResponse(
        tool_calls=(ToolCall(id="s1", name="submit_sql", arguments=arguments),),
        input_tokens=tokens,
    )
    complete = json.dumps({"status": "complete", "assumptions": []})
    return FakeLLMClient([reply for _ in range(count) for reply in (complete, submit)])


def ask(client: TestClient, connection: str) -> tuple[int, str]:
    with client.stream(
        "POST", f"/v1/connections/{connection}/ask", json={"question": "How many products?"}
    ) as response:
        return response.status_code, response.read().decode()


def usage(engine: Engine, tenant: str) -> tuple[int, int, int]:
    with tenant_transaction(engine, tenant) as connection:
        row = connection.execute(text("select questions, llm_calls, tokens from usage_daily")).one()
    return row.questions, row.llm_calls, row.tokens


def test_redis_buckets_behave_like_the_memory_ones():
    clock = Clock()
    buckets = RedisBuckets(Redis.from_url(redis_url()), clock)
    key = f"user:{secrets.token_hex(8)}"

    burst = [buckets.take(key, 2, 0.5) for _ in range(2)]
    refused = buckets.take(key, 2, 0.5)
    clock.now += 2

    assert burst == [0, 0]
    assert refused == pytest.approx(2.0)
    assert buckets.take(key, 2, 0.5) == 0
    assert buckets.take(f"user:{secrets.token_hex(8)}", 2, 0.5) == 0


def test_too_many_questions_a_minute_get_429_with_retry_after(engine: Engine):
    services = services_with(engine, limited(questions_per_minute_user=2), answers(0))
    client = sign_in(services)

    first, second = (client.post(NOWHERE, json={"question": "q"}) for _ in range(2))
    third = client.post(NOWHERE, json={"question": "q"})

    assert [first.status_code, second.status_code] == [404, 404]
    assert third.status_code == 429
    assert third.json()["error"]["code"] == "rate_limited"
    assert third.headers["retry-after"] == "30"


def test_the_daily_question_budget_stops_the_next_question(engine: Engine, shop_database: str):
    services = services_with(engine, limited(daily_questions=2), answers(2, tokens=50))
    client = sign_in(services)
    tenant = client.get("/v1/me").json()["tenant_id"]
    connection = connect_shop(client, shop_database)

    outcomes = [ask(client, connection) for _ in range(3)]

    assert [status for status, _ in outcomes] == [200, 200, 429]
    assert "event: done" in outcomes[1][1]
    refusal = json.loads(outcomes[2][1])["error"]
    assert refusal["code"] == "budget_exceeded"
    assert "midnight UTC" in refusal["details"]["hint"]
    assert usage(engine, tenant) == (2, 4, 100)


def test_the_question_that_crosses_the_token_budget_finishes(engine: Engine, shop_database: str):
    services = services_with(engine, limited(daily_tokens=100), answers(1, tokens=120))
    client = sign_in(services)
    tenant = client.get("/v1/me").json()["tenant_id"]
    connection = connect_shop(client, shop_database)

    crossing = ask(client, connection)
    after = ask(client, connection)

    assert crossing[0] == 200
    assert "event: done" in crossing[1]
    assert after[0] == 429
    assert usage(engine, tenant) == (1, 2, 120)


def test_budgets_are_per_workspace(engine: Engine, shop_database: str):
    model = answers(2)
    services = services_with(engine, limited(daily_questions=1), model)
    first, second = sign_in(services), sign_in(services)
    connections = [connect_shop(client, shop_database) for client in (first, second)]

    assert ask(first, connections[0])[0] == 200
    assert ask(second, connections[1])[0] == 200
    assert ask(first, connections[0])[0] == 429
