"""Traces, usage and the audit log through the API. Every sensitive action on a throwaway
database must leave exactly one audit row. Scripted model."""

import dataclasses
import json
import os
import secrets
import time
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from dbsay.config import LLMConfig
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.evals.local import USERS, connect_postgres, load_settings
from dbsay.llm import FakeLLMClient, LLMResponse, ToolCall
from dbsay.security.crypto import LocalKeyProvider
from dbsay_api.app import create_app
from dbsay_api.databases import LocalOpener
from dbsay_api.migrate import upgrade
from dbsay_api.platform_db import engine_for, tenant_transaction
from dbsay_api.services import Services
from dbsay_api.settings import ApiSettings
from dbsay_api.worker.ingestion import INGEST, Ingestion
from dbsay_api.worker.jobs import JobRunners
from fastapi.testclient import TestClient
from platform_urls import PlatformUrls
from pydantic import SecretStr
from sqlalchemy import Engine, text
from worker_support import local_egress, pagila_dsn

pytestmark = pytest.mark.integration

HEADERS = {"x-requested-with": "dbsay"}
KEYS = LocalKeyProvider(os.urandom(32))
MODEL = LLMConfig(base_url="https://llm.example/v1", api_key=SecretStr("unused"), model="scripted")
# purchase.customer_id has no foreign key, so ingestion infers the relationship.
SHOP = """
create schema shop;
create table shop.customer (customer_id int primary key, first_name text, active int not null);
create table shop.purchase (purchase_id int primary key, customer_id int not null, total int);
insert into shop.customer values (1, 'MARY', 1), (2, 'PATRICIA', 1), (3, 'LINDA', 1);
insert into shop.purchase values (10, 1, 5), (11, 2, 7), (12, 3, 9), (13, 1, 2);
grant usage on schema shop to dbsay_read, dbsay_write;
grant select on shop.customer, shop.purchase to dbsay_read;
grant select on shop.customer, shop.purchase to dbsay_write;
grant update on shop.customer to dbsay_write;
"""
COUNT = "select count(*) as customers from shop.customer"
DEACTIVATE = "update shop.customer set active = 0 where customer_id = 3"
_people = iter(range(25000, 26000))


@pytest.fixture(scope="module")
def engine(platform_database: PlatformUrls) -> Iterator[Engine]:
    upgrade(platform_database.owner)
    engine = engine_for(platform_database.app)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def shop_database() -> Iterator[str]:
    name = f"dbsay_activity_{secrets.token_hex(6)}"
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


@pytest.fixture(scope="module")
def services(engine: Engine) -> Services:
    embedder = FakeEmbedder()
    databases = LocalOpener(KEYS, local_egress())
    return Services(
        settings=ApiSettings(jwt_secret=SecretStr("s" * 40), test_login=True),
        engine=engine,
        keys=KEYS,
        databases=databases,
        jobs=JobRunners(engine, {INGEST: Ingestion(databases, engine, embedder)}, None),
        embedder=embedder,
        llm_config=MODEL,
    )


@dataclasses.dataclass
class Team:
    admin: TestClient
    analyst: TestClient
    analyst_id: str
    tenant: str
    connection: str


def sign_in(services: Services) -> TestClient:
    client = TestClient(create_app(services=services), headers=HEADERS)
    person = next(_people)
    client.post("/v1/auth/test-login", json={"github_id": person, "login": f"p{person}"})
    return client


@pytest.fixture(scope="module")
def team(engine: Engine, services: Services, shop_database: str) -> Team:
    admin, analyst = sign_in(services), sign_in(services)
    tenant = admin.get("/v1/me").json()["tenant_id"]
    analyst_id = analyst.get("/v1/me").json()["user_id"]
    with tenant_transaction(engine, tenant) as connection:
        connection.execute(
            text("insert into memberships (tenant_id, user_id, role) values (:t, :u, 'analyst')"),
            {"t": tenant, "u": analyst_id},
        )
    analyst.post("/v1/auth/tenant", json={"tenant_id": tenant})
    created = admin.post(
        "/v1/connections",
        json={
            "name": "shop",
            "read_dsn": pagila_dsn("read", shop_database),
            "write_dsn": pagila_dsn("write", shop_database),
            "write_policy": "self_confirmation",
        },
    )
    assert created.status_code == 201, created.text
    connection = created.json()["id"]
    job = admin.post(
        f"/v1/connections/{connection}/ingest", json={"schemas": ["shop"], "confirm": True}
    ).json()["job"]
    deadline = time.monotonic() + 60
    while admin.get(f"/v1/jobs/{job['id']}").json()["state"] in {"queued", "running"}:
        assert time.monotonic() < deadline
        time.sleep(0.1)
    admin.put(
        f"/v1/connections/{connection}/permissions",
        json={"user_id": analyst_id, "tables": ["shop.customer", "shop.purchase"]},
    )
    return Team(admin, analyst, analyst_id, tenant, connection)


def ask(
    services: Services, client: TestClient, connection: str, *replies: str | LLMResponse
) -> list[tuple[str, Any]]:
    model = FakeLLMClient([json.dumps({"status": "complete", "assumptions": []}), *replies])
    scripted = TestClient(
        create_app(services=dataclasses.replace(services, llm=model)),
        headers=HEADERS,
        cookies=client.cookies,
    )
    events: list[tuple[str, Any]] = []
    with scripted.stream(
        "POST", f"/v1/connections/{connection}/ask", json={"question": "How many customers?"}
    ) as response:
        name = ""
        for line in response.iter_lines():
            if line.startswith("event: "):
                name = line.removeprefix("event: ")
            elif line.startswith("data: "):
                events.append((name, json.loads(line.removeprefix("data: "))))
    return events


def submit(sql: str) -> LLMResponse:
    arguments = json.dumps({"sql": sql, "explanation": "Does it."})
    return LLMResponse(
        tool_calls=(ToolCall(id="s1", name="submit_sql", arguments=arguments),),
        input_tokens=30,
        output_tokens=5,
    )


def actions(client: TestClient, subject: str) -> list[str]:
    events = client.get("/v1/audit", params={"subject": subject, "limit": 200}).json()
    return sorted(event["action"] for event in events)


def test_each_sensitive_action_writes_one_audit_row(services: Services, team: Team):
    admin, base = team.admin, f"/v1/connections/{team.connection}"
    admin.patch(f"{base}/tables/shop.customer", json={"description": "People who buy."})
    relationship = next(
        link
        for link in admin.get(f"{base}/schema").json()["relationships"]
        if link["kind"] == "inferred"
    )
    admin.patch(f"{base}/relationships/{relationship['id']}", json={"confirmed": True})
    admin.post(f"{base}/glossary", json={"term": "Buyer", "definition": "A customer."})
    admin.delete(f"{base}/glossary/buyer")
    query = admin.post(f"{base}/verified-queries", json={"question": "Count", "sql": COUNT}).json()
    admin.delete(f"{base}/verified-queries/{query['id']}")
    proposal = ask(services, admin, team.connection, submit(DEACTIVATE))[-1][1]
    request = proposal["write_request_id"]
    admin.post(f"/v1/writes/{request}/approve", json={"sql_hash": proposal["sql_hash"]})
    executed = admin.post(f"/v1/writes/{request}/execute", headers={"idempotency-key": "k" * 8})

    assert executed.json()["state"] == "executed", executed.text
    assert actions(admin, team.connection) == [
        "connection.created",
        "glossary.term_removed",
        "glossary.term_saved",
        "ingestion.started",
        "permissions.changed",
        "schema.relationship_decided",
        "schema.table_edited",
        "verified_query.removed",
        "verified_query.saved",
    ]
    on_write = actions(admin, request)
    for state in ("previewed", "approved", "executed"):
        assert on_write.count(state) == 1, on_write


def test_deleting_a_connection_is_audited(services: Services, team: Team, shop_database: str):
    created = team.admin.post(
        "/v1/connections", json={"name": "spare", "read_dsn": pagila_dsn("read", shop_database)}
    ).json()
    team.admin.delete(f"/v1/connections/{created['id']}")

    assert actions(team.admin, created["id"]) == ["connection.created", "connection.deleted"]


def test_the_audit_log_is_narrowed_to_one_person(team: Team):
    me = team.admin.get("/v1/me").json()["user_id"]

    mine = team.admin.get("/v1/audit", params={"actor": me}).json()
    nobody = team.admin.get("/v1/audit", params={"actor": "someone-else"}).json()

    assert mine
    assert {event["actor"] for event in mine} == {me}
    assert nobody == []


def test_the_audit_log_pages_and_is_for_admins(team: Team):
    first = team.admin.get("/v1/audit", params={"limit": 2}).json()
    second = team.admin.get("/v1/audit", params={"limit": 2, "before": first[-1]["id"]}).json()

    assert len(first) == 2
    assert first[0]["id"] > first[1]["id"] > second[0]["id"]
    assert team.analyst.get("/v1/audit").status_code == 403


def test_traces_are_seen_by_their_asker_and_by_admins(services: Services, team: Team):
    mine = ask(services, team.analyst, team.connection, submit(COUNT))[0][1]["trace_id"]
    theirs = ask(services, team.admin, team.connection, submit(COUNT))[0][1]["trace_id"]

    own = team.analyst.get(f"/v1/traces/{mine}")
    by_admin = team.admin.get(f"/v1/traces/{mine}")
    not_mine = team.analyst.get(f"/v1/traces/{theirs}")
    listed = team.analyst.get("/v1/traces", params={"connection_id": team.connection}).json()
    all_listed = team.admin.get("/v1/traces", params={"connection_id": team.connection}).json()

    assert own.status_code == 200
    assert [span["name"] for span in own.json()["spans"]][:1] == ["rewrite"]
    assert own.json()["outcome"] == "answer"
    counts = [span["outputs"]["rows"] for span in own.json()["spans"] if "rows" in span["outputs"]]
    assert all(isinstance(count, int) for count in counts)  # how many rows, never the rows
    assert by_admin.status_code == 200
    assert not_mine.status_code == 404
    assert {trace["caller"] for trace in listed} == {team.analyst_id}
    assert {mine, theirs} <= {trace["id"] for trace in all_listed}


def test_usage_shows_today_and_what_is_left(services: Services, team: Team):
    before = team.admin.get("/v1/usage").json()
    ask(services, team.analyst, team.connection, submit(COUNT))
    after = team.admin.get("/v1/usage").json()

    assert after["today"]["questions"] == before["today"]["questions"] + 1
    assert after["today"]["tokens"] == before["today"]["tokens"] + 35
    assert after["questions_left"] == after["daily_questions"] - after["today"]["questions"]
    assert after["days"][0] == after["today"]
    assert team.analyst.get("/v1/usage").status_code == 403
