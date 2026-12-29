"""/v1/writes on a throwaway database: both approval policies, the second-person rule, who may
run a write, and a repeated execute that changes nothing more."""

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
SHOP = """
drop schema if exists shop cascade;
create schema shop;
create table shop.customer (customer_id int primary key, first_name text, active int not null);
insert into shop.customer values (1, 'MARY', 1), (2, 'PATRICIA', 1), (3, 'LINDA', 1);
grant usage on schema shop to dbsay_read, dbsay_write;
grant select on shop.customer to dbsay_read;
grant select, update on shop.customer to dbsay_write;
"""
# Running twice would leave -1, so the value shows how many times it ran.
DEACTIVATE = "update shop.customer set active = active - 1 where customer_id = 3"
_people = iter(range(19000, 20000))


@pytest.fixture(scope="module")
def engine(platform_database: PlatformUrls) -> Iterator[Engine]:
    upgrade(platform_database.owner)
    engine = engine_for(platform_database.app)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def shop_database() -> Iterator[str]:
    name = f"dbsay_writes_api_{secrets.token_hex(6)}"
    with connect_postgres(load_settings(), "pagila", "admin") as admin:
        admin.autocommit = True
        admin.execute(f"create database {name} template template0".encode())
        try:
            yield name
        finally:
            admin.execute(f"drop database {name} with (force)".encode())


def shop_admin(database: str) -> psycopg.Connection:
    settings = load_settings()
    return psycopg.connect(
        host="127.0.0.1",
        port=settings.ports["pagila"],
        dbname=database,
        user=USERS["admin"],
        password=settings.passwords["admin"],
        autocommit=True,
    )


def active_of_linda(database: str) -> int:
    with shop_admin(database) as connection:
        row = connection.execute(
            b"select active from shop.customer where customer_id = 3"
        ).fetchone()
        assert row is not None
        return int(row[0])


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
    services: Services
    admin: TestClient
    analyst: TestClient
    admin_id: str
    analyst_id: str
    tenant: str


def sign_in(services: Services) -> TestClient:
    client = TestClient(create_app(services=services), headers=HEADERS)
    person = next(_people)
    client.post("/v1/auth/test-login", json={"github_id": person, "login": f"p{person}"})
    return client


@pytest.fixture(scope="module")
def team(engine: Engine, services: Services) -> Team:
    admin, analyst = sign_in(services), sign_in(services)
    tenant = admin.get("/v1/me").json()["tenant_id"]
    admin_id = admin.get("/v1/me").json()["user_id"]
    analyst_id = analyst.get("/v1/me").json()["user_id"]
    with tenant_transaction(engine, tenant) as connection:
        connection.execute(
            text("insert into memberships (tenant_id, user_id, role) values (:t, :u, 'analyst')"),
            {"t": tenant, "u": analyst_id},
        )
    analyst.post("/v1/auth/tenant", json={"tenant_id": tenant})
    return Team(services, admin, analyst, admin_id, analyst_id, tenant)


@pytest.fixture
def shop(shop_database: str) -> str:
    with shop_admin(shop_database) as connection:
        connection.execute(SHOP.encode())
    return shop_database


def connect_shop(team: Team, database: str, policy: str) -> str:
    created = team.admin.post(
        "/v1/connections",
        json={
            "name": f"shop {policy}",
            "read_dsn": pagila_dsn("read", database),
            "write_dsn": pagila_dsn("write", database),
            "write_policy": policy,
        },
    )
    assert created.status_code == 201, created.text
    connection = created.json()["id"]
    job = team.admin.post(
        f"/v1/connections/{connection}/ingest", json={"schemas": ["shop"], "confirm": True}
    ).json()["job"]
    deadline = time.monotonic() + 60
    while team.admin.get(f"/v1/jobs/{job['id']}").json()["state"] in {"queued", "running"}:
        assert time.monotonic() < deadline
        time.sleep(0.1)
    granted = team.admin.put(
        f"/v1/connections/{connection}/permissions",
        json={"user_id": team.analyst_id, "tables": ["shop.customer"]},
    )
    assert granted.status_code == 200, granted.text
    return str(connection)


def propose(team: Team, client: TestClient, connection: str) -> dict[str, Any]:
    arguments = json.dumps({"sql": DEACTIVATE, "explanation": "Marks LINDA inactive."})
    model = FakeLLMClient(
        [
            json.dumps({"status": "complete", "assumptions": []}),
            LLMResponse(tool_calls=(ToolCall(id="w1", name="submit_sql", arguments=arguments),)),
        ]
    )
    scripted = TestClient(
        create_app(services=dataclasses.replace(team.services, llm=model)),
        headers=HEADERS,
        cookies=client.cookies,
    )
    events = []
    with scripted.stream(
        "POST", f"/v1/connections/{connection}/ask", json={"question": "Deactivate LINDA"}
    ) as response:
        name = ""
        for line in response.iter_lines():
            if line.startswith("event: "):
                name = line.removeprefix("event: ")
            elif line.startswith("data: "):
                events.append((name, json.loads(line.removeprefix("data: "))))
    assert events[-1][0] == "write_proposal", events
    return events[-1][1]


def key() -> dict[str, str]:
    return {"idempotency-key": secrets.token_hex(8)}


def test_self_confirmation_then_one_run_however_often_execute_is_sent(team: Team, shop: str):
    connection = connect_shop(team, shop, "self_confirmation")
    proposal = propose(team, team.admin, connection)
    request = proposal["write_request_id"]

    approved = team.admin.post(
        f"/v1/writes/{request}/approve", json={"sql_hash": proposal["sql_hash"]}
    )
    no_key = team.admin.post(f"/v1/writes/{request}/execute")
    first = team.admin.post(f"/v1/writes/{request}/execute", headers=key())
    again = team.admin.post(f"/v1/writes/{request}/execute", headers=key())

    assert approved.json()["approval_kind"] == "self_confirmation"
    assert no_key.status_code == 422
    assert first.json()["state"] == "executed", first.text
    assert again.json() == first.json()
    assert active_of_linda(shop) == 0


def test_a_proposal_stays_in_its_thread_without_the_sample_rows(team: Team, shop: str):
    connection = connect_shop(team, shop, "self_confirmation")
    proposal = propose(team, team.admin, connection)
    assert proposal["sample_rows"]

    [thread] = team.admin.get(f"/v1/connections/{connection}/conversations").json()["conversations"]
    shown = team.admin.get(f"/v1/conversations/{thread['id']}").json()

    [turn] = shown["turns"]
    assert (turn["outcome"], turn["sql"]) == ("write_proposal", proposal["sql"])
    assert turn["write_request_id"] == proposal["write_request_id"]
    assert "sample_rows" not in turn


def test_second_person_rule(team: Team, shop: str):
    connection = connect_shop(team, shop, "second_person")
    proposal = propose(team, team.analyst, connection)
    request = proposal["write_request_id"]

    own = team.analyst.post(
        f"/v1/writes/{request}/approve", json={"sql_hash": proposal["sql_hash"]}
    )
    other = team.admin.post(
        f"/v1/writes/{request}/approve", json={"sql_hash": proposal["sql_hash"]}
    )
    run = team.analyst.post(f"/v1/writes/{request}/execute", headers=key())

    assert own.status_code == 403
    assert "second person" in own.json()["error"]["message"]
    assert other.json()["approval_kind"] == "second_person"
    assert other.json()["approved_by"] == team.admin_id
    assert run.json()["state"] == "executed", run.text
    assert active_of_linda(shop) == 0


def test_an_approval_names_the_statement_it_saw(team: Team, shop: str):
    connection = connect_shop(team, shop, "self_confirmation")
    request = propose(team, team.admin, connection)["write_request_id"]

    response = team.admin.post(f"/v1/writes/{request}/approve", json={"sql_hash": "0" * 64})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "write_conflict"


def test_only_the_requester_or_approver_runs_it(team: Team, shop: str):
    connection = connect_shop(team, shop, "self_confirmation")
    proposal = propose(team, team.admin, connection)
    request = proposal["write_request_id"]
    team.admin.post(f"/v1/writes/{request}/approve", json={"sql_hash": proposal["sql_hash"]})

    response = team.analyst.post(f"/v1/writes/{request}/execute", headers=key())

    assert response.status_code == 403
    assert active_of_linda(shop) == 1


def test_a_rejected_write_is_listed_and_never_runs(team: Team, shop: str):
    connection = connect_shop(team, shop, "self_confirmation")
    request = propose(team, team.analyst, connection)["write_request_id"]

    pending = team.admin.get("/v1/writes", params={"state": "previewed"}).json()
    rejected = team.analyst.post(f"/v1/writes/{request}/reject")
    run = team.analyst.post(f"/v1/writes/{request}/execute", headers=key())

    assert request in [item["id"] for item in pending]
    assert rejected.json()["state"] == "rejected"
    assert run.status_code == 409
    assert active_of_linda(shop) == 1


def test_an_analyst_does_not_see_writes_on_hidden_tables(team: Team, shop: str):
    connection = connect_shop(team, shop, "self_confirmation")
    request = propose(team, team.admin, connection)["write_request_id"]
    team.admin.put(
        f"/v1/connections/{connection}/permissions",
        json={"user_id": team.analyst_id, "tables": []},
    )

    assert team.analyst.get(f"/v1/writes/{request}").status_code == 404
    listed = team.analyst.get("/v1/writes").json()
    assert request not in [item["id"] for item in listed]
    assert team.admin.get(f"/v1/writes/{request}").status_code == 200
