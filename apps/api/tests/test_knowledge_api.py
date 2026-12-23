"""Glossary, verified queries and feedback through the API: who may change them, what an analyst
sees, and that the next question uses them. Pagila, scripted model."""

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
FILMS_PER_CATEGORY = (
    "select c.name, count(*) as films from category c"
    " join film_category fc on fc.category_id = c.category_id group by c.name order by c.name"
)
_people = iter(range(21000, 22000))


def complete() -> str:
    return json.dumps({"status": "complete", "assumptions": []})


def submit(sql: str) -> LLMResponse:
    arguments = json.dumps({"sql": sql, "explanation": "Counts them."})
    return LLMResponse(tool_calls=(ToolCall(id="s1", name="submit_sql", arguments=arguments),))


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


def scripted(services: Services, client: TestClient, model: FakeLLMClient) -> TestClient:
    with_model = dataclasses.replace(services, llm=model)
    return TestClient(create_app(services=with_model), headers=HEADERS, cookies=client.cookies)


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


def glossary(team: Team) -> str:
    return f"/v1/connections/{team.connection}/glossary"


def queries(team: Team) -> str:
    return f"/v1/connections/{team.connection}/verified-queries"


def answered(
    services: Services,
    team: Team,
    client: TestClient,
    question: str = "How many films per category?",
) -> tuple[str, FakeLLMClient]:
    """Ask a question that gets answered; return its trace id and the model that saw it."""
    model = FakeLLMClient([complete(), submit(FILMS_PER_CATEGORY)])
    events = ask(scripted(services, client, model), team.connection, question)
    assert events[-1][0] == "done", events
    return events[0][1]["trace_id"], model


def test_a_term_reaches_the_next_question(services: Services, team: Team):
    added = team.admin.post(
        glossary(team),
        json={
            "term": "Family film",
            "synonyms": ["kids film", " kids film "],
            "definition": "A film rated G or PG.",
            # The asker is an analyst: a hint that names no table is left out for them.
            "sql_hint": "film.rating in ('G', 'PG')",
        },
    )
    _, model = answered(services, team, team.analyst, "How many family films per category?")

    assert added.status_code == 201, added.text
    assert added.json()["synonyms"] == ["kids film"]
    assert "A film rated G or PG." in everything_sent(model)
    team.admin.delete(f"{glossary(team)}/family film")


def test_names_are_unique_ignoring_case(team: Team):
    first = team.admin.post(glossary(team), json={"term": "Rental", "definition": "One loan."})
    again = team.admin.post(glossary(team), json={"term": "rental", "definition": "Other."})
    edited = team.admin.patch(f"{glossary(team)}/RENTAL", json={"definition": "One DVD loan."})

    assert first.status_code == 201
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "already_exists"
    assert edited.json()["definition"] == "One DVD loan."
    assert team.admin.delete(f"{glossary(team)}/rental").status_code == 204
    assert team.admin.delete(f"{glossary(team)}/rental").status_code == 404


def test_a_rename_replaces_the_old_name(team: Team):
    team.admin.post(glossary(team), json={"term": "Late fee", "definition": "Paid late."})
    team.admin.post(glossary(team), json={"term": "Deposit", "definition": "Paid first."})

    onto_other = team.admin.patch(f"{glossary(team)}/late fee", json={"term": "Deposit"})
    renamed = team.admin.patch(f"{glossary(team)}/late fee", json={"term": "Overdue fee"})
    names = [term["term"] for term in team.admin.get(glossary(team)).json()]

    assert onto_other.status_code == 409
    assert renamed.status_code == 200, renamed.text
    assert "Overdue fee" in names
    assert "Late fee" not in names
    for name in ("overdue fee", "deposit"):
        team.admin.delete(f"{glossary(team)}/{name}")


def test_a_hint_must_parse(team: Team):
    response = team.admin.post(
        glossary(team), json={"term": "Broken", "definition": "x", "sql_hint": "rating in ("}
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_an_analyst_reads_only_terms_on_their_tables(team: Team):
    team.admin.post(
        glossary(team),
        json={
            "term": "Long film",
            "definition": "Over two hours.",
            "sql_hint": "film.length > 120",
        },
    )
    team.admin.post(
        glossary(team),
        json={
            "term": "Active customer",
            "definition": "Can rent.",
            "sql_hint": "customer.activebool",
        },
    )

    seen = [term["term"] for term in team.analyst.get(glossary(team)).json()]
    refused = team.analyst.post(glossary(team), json={"term": "Mine", "definition": "x"})

    assert "Long film" in seen
    assert "Active customer" not in seen
    assert refused.status_code == 403
    for name in ("long film", "active customer"):
        team.admin.delete(f"{glossary(team)}/{name}")


def test_a_verified_query_must_be_a_guarded_read(team: Team):
    saved = team.admin.post(
        queries(team), json={"question": "Films per category", "sql": FILMS_PER_CATEGORY}
    )
    write = team.admin.post(
        queries(team), json={"question": "Drop it", "sql": "delete from film where film_id = 1"}
    )
    unknown = team.admin.post(
        queries(team), json={"question": "Pay", "sql": "select amount from salaries"}
    )

    assert saved.status_code == 201, saved.text
    assert saved.json()["tables"] == GRANTED[:1] + GRANTED[2:]
    assert saved.json()["source"] == "seed"
    assert write.status_code == 422
    assert write.json()["error"]["code"] == "guard_rejected"
    assert unknown.status_code == 422
    query_id = saved.json()["id"]
    assert query_id in [query["id"] for query in team.admin.get(queries(team)).json()]
    assert team.admin.delete(f"{queries(team)}/{query_id}").status_code == 204
    assert team.admin.delete(f"{queries(team)}/{query_id}").status_code == 404


def test_verified_queries_are_for_admins(team: Team):
    assert team.analyst.get(queries(team)).status_code == 403
    response = team.analyst.post(queries(team), json={"question": "q", "sql": FILMS_PER_CATEGORY})
    assert response.status_code == 403


def test_a_body_gives_one_source_for_the_query(team: Team):
    both = team.admin.post(
        queries(team), json={"question": "q", "sql": FILMS_PER_CATEGORY, "trace_id": "t"}
    )
    half = team.admin.post(queries(team), json={"question": "q"})

    assert both.status_code == 422
    assert half.status_code == 422


def test_only_the_asker_gives_feedback(services: Services, team: Team):
    trace_id, _ = answered(services, team, team.analyst)

    by_admin = team.admin.post("/v1/feedback", json={"trace_id": trace_id, "correct": True})
    by_asker = team.analyst.post("/v1/feedback", json={"trace_id": trace_id, "correct": False})

    assert by_admin.status_code == 404
    assert by_asker.json() == {"trace_id": trace_id, "correct": False}


def test_an_answer_marked_right_can_be_promoted(services: Services, team: Team):
    trace_id, _ = answered(services, team, team.analyst)
    too_early = team.admin.post(queries(team), json={"trace_id": trace_id})
    team.analyst.post("/v1/feedback", json={"trace_id": trace_id, "correct": True})

    promoted = team.admin.post(queries(team), json={"trace_id": trace_id})

    assert too_early.status_code == 404
    assert promoted.status_code == 201, promoted.text
    assert promoted.json()["source"] == "user_feedback"
    assert promoted.json()["question"] == "How many films per category?"
    assert promoted.json()["sql"] == FILMS_PER_CATEGORY
    team.admin.delete(f"{queries(team)}/{promoted.json()['id']}")


def test_each_change_writes_an_audit_line(engine: Engine, team: Team):
    team.admin.post(glossary(team), json={"term": "Audited", "definition": "x"})
    team.admin.delete(f"{glossary(team)}/audited")

    with tenant_transaction(engine, team.tenant) as connection:
        actions = list(
            connection.execute(
                text(
                    "select action from audit_log where details->>'term' = 'Audited'"
                    " or details->>'term' = 'audited' order by id"
                )
            ).scalars()
        )
    assert actions == ["glossary.term_saved", "glossary.term_removed"]
