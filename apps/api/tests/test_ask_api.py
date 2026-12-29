"""/ask on Pagila with a scripted model: the full event sequence for an answer and for a
clarification, follow-ups in a conversation, and the errors that come before the stream."""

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
FILMS_PER_CATEGORY = (
    "select c.name, count(*) as films from category c"
    " join film_category fc on fc.category_id = c.category_id group by c.name order by c.name"
)
_people = iter(range(15000, 16000))


def complete() -> str:
    return json.dumps({"status": "complete", "assumptions": []})


def submit(sql: str) -> LLMResponse:
    arguments = json.dumps({"sql": sql, "explanation": "From the category and film tables."})
    return LLMResponse(tool_calls=(ToolCall(id="c1", name="submit_sql", arguments=arguments),))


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
class Signed:
    client: TestClient
    connection: str


@pytest.fixture(scope="module")
def pagila(services: Services) -> Signed:
    client = TestClient(create_app(services=services), headers=HEADERS)
    person = next(_people)
    client.post("/v1/auth/test-login", json={"github_id": person, "login": f"p{person}"})
    created = client.post(
        "/v1/connections", json={"name": "pagila", "read_dsn": pagila_dsn("read")}
    ).json()
    job = client.post(
        f"/v1/connections/{created['id']}/ingest", json={"schemas": ["public"], "confirm": True}
    ).json()["job"]
    deadline = time.monotonic() + 120
    while client.get(f"/v1/jobs/{job['id']}").json()["state"] in {"queued", "running"}:
        assert time.monotonic() < deadline
        time.sleep(0.1)
    return Signed(client, created["id"])


def with_model(services: Services, pagila: Signed, *replies: str | LLMResponse) -> TestClient:
    """The same session on an app whose model gives these replies."""
    scripted = dataclasses.replace(services, llm=FakeLLMClient(list(replies)))
    return TestClient(create_app(services=scripted), headers=HEADERS, cookies=pagila.client.cookies)


def ask(client: TestClient, connection: str, **body: Any) -> list[tuple[str, Any]]:
    events = []
    with client.stream("POST", f"/v1/connections/{connection}/ask", json=body) as response:
        assert response.status_code == 200, response.read()
        assert response.headers["content-type"].startswith("text/event-stream")
        name = ""
        for line in response.iter_lines():
            if line.startswith("event: "):
                name = line.removeprefix("event: ")
            elif line.startswith("data: "):
                events.append((name, json.loads(line.removeprefix("data: "))))
    return events


def test_an_answer_streams_the_full_sequence(services: Services, pagila: Signed):
    client = with_model(services, pagila, complete(), submit(FILMS_PER_CATEGORY))

    events = ask(client, pagila.connection, question="How many films are in each category?")

    names = [name for name, _ in events]
    assert names == ["started", "rewritten", "retrieved", "sql", "rows", "warnings", "done"]
    started, retrieved, rows = events[0][1], events[2][1], events[4][1]
    assert started["trace_id"]
    assert started["conversation_id"]
    assert "public.category" in retrieved["tables"]
    assert rows["columns"] == ["name", "films"]
    assert ["Action", 149] in rows["rows"]


def test_a_clarification_streams_until_the_question_back(services: Services, pagila: Signed):
    verdict = json.dumps(
        {
            "status": "needs_clarification",
            "clarifying_question": "Which store do you mean?",
            "options": ["Store 1", "Store 2"],
        }
    )
    client = with_model(services, pagila, verdict)

    events = ask(client, pagila.connection, question="How many rentals did the store have?")

    assert [name for name, _ in events] == ["started", "rewritten", "retrieved", "clarification"]
    assert events[-1][1]["clarifying_question"] == "Which store do you mean?"


def test_a_follow_up_uses_the_conversation(services: Services, pagila: Signed):
    first = with_model(services, pagila, complete(), submit(FILMS_PER_CATEGORY))
    conversation = ask(first, pagila.connection, question="How many films are in each category?")[
        0
    ][1]["conversation_id"]
    rewritten = json.dumps(
        {"standalone_question": "How many films are in the Action category?", "changed": True}
    )
    action_only = FILMS_PER_CATEGORY.replace("group by", "where c.name = 'Action' group by")
    second = with_model(services, pagila, rewritten, complete(), submit(action_only))

    events = ask(
        second, pagila.connection, question="and only Action?", conversation_id=conversation
    )

    assert events[1] == ("rewritten", {"standalone": "How many films are in the Action category?"})
    assert events[4][1]["rows"] == [["Action", 149]]
    history = second.get(f"/v1/conversations/{conversation}").json()
    assert [(turn["question"], turn["standalone_question"]) for turn in history["turns"]] == [
        ("How many films are in each category?", "How many films are in each category?"),
        ("and only Action?", "How many films are in the Action category?"),
    ]


def test_a_thread_keeps_every_outcome_and_the_model_only_answers(
    services: Services, engine: Engine, pagila: Signed
):
    asks_back = json.dumps(
        {
            "status": "needs_clarification",
            "clarifying_question": "Which store do you mean?",
            "options": ["Store 1", "Store 2"],
        }
    )
    reason = json.dumps({"reason": "There is no table with the weather."})
    refuses = LLMResponse(tool_calls=(ToolCall(id="c1", name="cannot_answer", arguments=reason),))
    answers = with_model(services, pagila, asks_back, complete(), refuses)
    first = ask(answers, pagila.connection, question="How many rentals did the store have?")
    conversation = first[0][1]["conversation_id"]
    # Neither outcome gives the model any history, so these two aren't rewritten.
    second = ask(answers, pagila.connection, question="Did it rain?", conversation_id=conversation)
    last = with_model(services, pagila, complete(), submit(FILMS_PER_CATEGORY))
    third = ask(
        last,
        pagila.connection,
        question="How many films are in each category?",
        conversation_id=conversation,
    )

    shown = last.get(f"/v1/conversations/{conversation}").json()

    assert shown["title"] == "How many rentals did the store have?"
    asked, refused, answered = shown["turns"]
    assert [turn["outcome"] for turn in shown["turns"]] == ["clarification", "refusal", "answer"]
    assert asked["clarifying_question"] == "Which store do you mean?"
    assert asked["options"] == ["Store 1", "Store 2"]
    assert (refused["question"], refused["sql"]) == ("Did it rain?", None)
    assert refused["reason"] == "There is no table with the weather."
    assert answered["sql"] == next(data for name, data in third if name == "sql")["sql"]
    assert [turn["trace_id"] for turn in shown["turns"]] == [
        events[0][1]["trace_id"] for events in (first, second, third)
    ]
    assert last.get(f"/v1/traces/{answered['trace_id']}").status_code == 200

    tenant = last.get("/v1/me").json()["tenant_id"]
    with tenant_transaction(engine, tenant) as connection:
        kept = (
            connection.execute(
                text(
                    "select record::text from conversation_turns"
                    " where conversation_id::text = :id"
                    " union all select record::text from messages where conversation_id = :id"
                ),
                {"id": conversation},
            )
            .scalars()
            .all()
        )
    assert len(kept) == 4  # three turns for the person, one answer for the model
    rows = next(data for name, data in third if name == "rows")["rows"]
    assert any(row[0] == "Animation" for row in rows)
    assert not any("Animation" in record for record in kept)


def test_someone_else_can_not_continue_or_read_a_conversation(services: Services, pagila: Signed):
    first = with_model(services, pagila, complete(), submit(FILMS_PER_CATEGORY))
    conversation = ask(first, pagila.connection, question="How many films are in each category?")[
        0
    ][1]["conversation_id"]
    scripted = dataclasses.replace(services, llm=FakeLLMClient([]))
    other = TestClient(create_app(services=scripted), headers=HEADERS)
    person = next(_people)
    other.post("/v1/auth/test-login", json={"github_id": person, "login": f"p{person}"})

    assert other.get(f"/v1/conversations/{conversation}").status_code == 404
    response = other.post(
        f"/v1/connections/{pagila.connection}/ask",
        json={"question": "and Comedy?", "conversation_id": conversation},
    )
    assert response.status_code == 404


def test_without_a_model_the_api_says_what_to_set(services: Services, pagila: Signed):
    response = pagila.client.post(
        f"/v1/connections/{pagila.connection}/ask", json={"question": "How many films?"}
    )

    assert response.status_code == 422
    assert "DBSAY_API_LLM_MODEL" in response.json()["error"]["details"]["hint"]


def test_a_connection_not_read_yet_answers_with_a_json_error(services: Services, pagila: Signed):
    client = with_model(services, pagila)
    created = client.post(
        "/v1/connections", json={"name": "fresh", "read_dsn": pagila_dsn("read")}
    ).json()

    response = client.post(
        f"/v1/connections/{created['id']}/ask", json={"question": "How many films?"}
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ingestion_incomplete"


def test_an_unknown_timezone_is_refused_before_the_question_runs(
    services: Services, pagila: Signed
):
    client = with_model(services, pagila)

    response = client.post(
        f"/v1/connections/{pagila.connection}/ask",
        json={"question": "How many films?", "timezone": "Mars/Olympus_Mons"},
    )

    assert response.status_code == 422
    [problem] = response.json()["error"]["details"]["problems"]
    assert problem["field"] == "body.timezone"
    assert "Mars/Olympus_Mons" in problem["problem"]
