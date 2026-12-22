"""Table permissions: the endpoints, and proof that an analyst's question can't bring a table
they may not see into a prompt, a tool result, or SQL. Pagila, scripted model."""

import dataclasses
import json
import os
import time
from collections.abc import Iterator
from typing import Any

import pytest
from dbsay.config import LLMConfig
from dbsay.embeddings.fake import FakeEmbedder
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
GRANTED = ["public.category", "public.film", "public.film_category"]
# Columns of public.customer that no granted table has.
CUSTOMER_ONLY = ("customer_id", "first_name", "email", "activebool")
FILMS_PER_CATEGORY = (
    "select c.name, count(*) as films from category c"
    " join film_category fc on fc.category_id = c.category_id group by c.name order by c.name"
)
_people = iter(range(17000, 18000))


def complete() -> str:
    return json.dumps({"status": "complete", "assumptions": []})


def submit(sql: str) -> LLMResponse:
    arguments = json.dumps({"sql": sql, "explanation": "Counts them."})
    return LLMResponse(tool_calls=(ToolCall(id="s1", name="submit_sql", arguments=arguments),))


def look_up(*tables: str) -> LLMResponse:
    arguments = json.dumps({"tables": list(tables)})
    return LLMResponse(tool_calls=(ToolCall(id="l1", name="lookup_schema", arguments=arguments),))


@pytest.fixture(scope="module")
def engine(platform_database: PlatformUrls) -> Iterator[Engine]:
    upgrade(platform_database.owner)
    engine = engine_for(platform_database.app)
    yield engine
    engine.dispose()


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
def team(engine: Engine, services: Services) -> Team:
    admin, analyst = sign_in(services), sign_in(services)
    tenant = admin.get("/v1/me").json()["tenant_id"]
    analyst_id = analyst.get("/v1/me").json()["user_id"]
    with tenant_transaction(engine, tenant) as connection:
        connection.execute(
            text(
                "insert into memberships (tenant_id, user_id, role)"
                " values (:tenant, :user, 'analyst')"
            ),
            {"tenant": tenant, "user": analyst_id},
        )
    switched = analyst.post("/v1/auth/tenant", json={"tenant_id": tenant})
    assert switched.status_code == 200, switched.text
    created = admin.post(
        "/v1/connections", json={"name": "pagila", "read_dsn": pagila_dsn("read")}
    ).json()
    job = admin.post(
        f"/v1/connections/{created['id']}/ingest", json={"schemas": ["public"], "confirm": True}
    ).json()["job"]
    deadline = time.monotonic() + 120
    while admin.get(f"/v1/jobs/{job['id']}").json()["state"] in {"queued", "running"}:
        assert time.monotonic() < deadline
        time.sleep(0.1)
    granted = admin.put(
        f"/v1/connections/{created['id']}/permissions",
        json={"user_id": analyst_id, "tables": GRANTED},
    )
    assert granted.status_code == 200, granted.text
    return Team(admin, analyst, analyst_id, tenant, created["id"])


def analyst_with(services: Services, team: Team, model: FakeLLMClient) -> TestClient:
    scripted = dataclasses.replace(services, llm=model)
    return TestClient(create_app(services=scripted), headers=HEADERS, cookies=team.analyst.cookies)


def ask(client: TestClient, connection: str, question: str) -> list[tuple[str, Any]]:
    events: list[tuple[str, Any]] = []
    with client.stream(
        "POST", f"/v1/connections/{connection}/ask", json={"question": question}
    ) as response:
        assert response.status_code == 200, response.read()
        name = ""
        for line in response.iter_lines():
            if line.startswith("event: "):
                name = line.removeprefix("event: ")
            elif line.startswith("data: "):
                events.append((name, json.loads(line.removeprefix("data: "))))
    return events


def everything_sent(model: FakeLLMClient) -> str:
    return json.dumps([[message.model_dump(mode="json") for message in r] for r in model.requests])


def test_an_admin_sees_each_members_tables(team: Team):
    found = team.admin.get(f"/v1/connections/{team.connection}/permissions").json()

    by_role = {member["role"]: member for member in found["members"]}
    assert by_role["admin"]["tables"] is None
    assert by_role["analyst"]["tables"] == GRANTED


def test_grants_name_real_tables_and_real_members(team: Team):
    unknown_table = team.admin.put(
        f"/v1/connections/{team.connection}/permissions",
        json={"user_id": team.analyst_id, "tables": ["public.salaries"]},
    )
    stranger = team.admin.put(
        f"/v1/connections/{team.connection}/permissions",
        json={"user_id": "00000000-0000-0000-0000-000000000000", "tables": []},
    )

    assert unknown_table.status_code == 422
    assert unknown_table.json()["error"]["code"] == "invalid_request"
    assert stranger.status_code == 404


def test_an_analyst_can_not_change_permissions(team: Team):
    assert team.analyst.get(f"/v1/connections/{team.connection}/permissions").status_code == 403
    response = team.analyst.put(
        f"/v1/connections/{team.connection}/permissions",
        json={"user_id": team.analyst_id, "tables": ["public.customer"]},
    )
    assert response.status_code == 403


def test_a_grant_writes_an_audit_line(engine: Engine, team: Team):
    with tenant_transaction(engine, team.tenant) as connection:
        actions = connection.execute(
            text("select details from audit_log where action = 'permissions.changed'")
        ).scalars()
        assert {"user_id": team.analyst_id, "tables": GRANTED} in list(actions)


def test_the_analysts_schema_shows_only_granted_tables(team: Team):
    found = team.analyst.get(f"/v1/connections/{team.connection}/schema").json()

    assert sorted(table["ref"] for table in found["tables"]) == GRANTED


def test_a_forbidden_table_never_reaches_the_prompt_or_runs(services: Services, team: Team):
    customers = "select count(*) from customer"
    model = FakeLLMClient([complete(), submit(customers), submit(customers), submit(customers)])

    events = ask(analyst_with(services, team, model), team.connection, "How many customers?")

    names = [name for name, _ in events]
    assert "rows" not in names
    assert events[-1][0] == "error"
    assert events[-1][1]["code"] == "generation_failed"
    assert names.count("sql") == 0  # no draft passed the guard, so none was shown
    assert "public.customer" not in events[2][1]["tables"]  # retrieved
    sent = everything_sent(model)
    assert not [column for column in CUSTOMER_ONLY if column in sent]


def test_a_lookup_of_a_forbidden_table_says_nothing_about_it(services: Services, team: Team):
    model = FakeLLMClient([complete(), look_up("public.customer"), submit(FILMS_PER_CATEGORY)])

    events = ask(analyst_with(services, team, model), team.connection, "Films per category?")

    tool_results = [
        message.content
        for message in model.requests[-1]
        if message.role == "tool" and message.content is not None
    ]
    assert tool_results
    assert not [column for column in CUSTOMER_ONLY if column in " ".join(tool_results)]
    assert ["Action", 149] in events[4][1]["rows"]


def test_the_same_question_works_for_the_admin(services: Services, team: Team):
    model = FakeLLMClient([complete(), submit("select count(*) as customers from customer")])
    scripted = dataclasses.replace(services, llm=model)
    admin = TestClient(create_app(services=scripted), headers=HEADERS, cookies=team.admin.cookies)

    events = ask(admin, team.connection, "How many customers?")

    assert events[4] == ("rows", {"columns": ["customers"], "rows": [[599]], "truncated": False})
