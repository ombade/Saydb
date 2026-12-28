"""Listing, reading, renaming and deleting threads: paging, search, and that nobody but the
person who started a thread reaches it. Also the copy that migration 0003 makes."""

import dataclasses
import json
import os
from collections.abc import Iterator
from uuid import uuid4

import pytest
from dbsay.models import Turn
from dbsay.security.crypto import LocalKeyProvider
from dbsay_api.app import create_app
from dbsay_api.auth.dependencies import Principal
from dbsay_api.connections.threads import TurnRecord, record_turn, start_thread
from dbsay_api.migrate import downgrade, upgrade
from dbsay_api.platform_db import engine_for, tenant_transaction
from dbsay_api.services import Services
from dbsay_api.settings import ApiSettings
from dbsay_api.store import PostgresStateStore
from fastapi.testclient import TestClient
from platform_urls import PlatformUrls
from pydantic import SecretStr
from sqlalchemy import Engine, text

pytestmark = pytest.mark.integration

HEADERS = {"x-requested-with": "dbsay"}
_people = iter(range(31000, 32000))


@pytest.fixture(scope="module")
def engine(platform_database: PlatformUrls) -> Iterator[Engine]:
    upgrade(platform_database.owner)
    engine = engine_for(platform_database.app)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def services(engine: Engine) -> Services:
    return Services(
        settings=ApiSettings(jwt_secret=SecretStr("t" * 40), test_login=True),
        engine=engine,
        keys=LocalKeyProvider(os.urandom(32)),
    )


@dataclasses.dataclass
class Person:
    client: TestClient
    principal: Principal

    def threads(self, connection_id: str, **query: str | int) -> list[str]:
        response = self.client.get(f"/v1/connections/{connection_id}/conversations", params=query)
        assert response.status_code == 200, response.text
        return [thread["id"] for thread in response.json()["conversations"]]


def sign_in(services: Services) -> Person:
    client = TestClient(create_app(services=services), headers=HEADERS)
    number = next(_people)
    client.post("/v1/auth/test-login", json={"github_id": number, "login": f"t{number}"})
    me = client.get("/v1/me").json()
    return Person(client, Principal(me["user_id"], me["tenant_id"], "admin"))


@pytest.fixture
def ana(services: Services) -> Person:
    return sign_in(services)


@pytest.fixture
def pagila(engine: Engine, ana: Person) -> str:
    return add_connection(engine, ana)


def add_connection(engine: Engine, person: Person) -> str:
    connection_id = str(uuid4())
    tenant = person.principal.tenant_id
    with tenant_transaction(engine, tenant) as connection:
        connection.execute(
            text(
                "insert into connections (id, tenant_id, name, dialect, read_dsn_enc, status)"
                " values (:id, :tenant, 'pagila', 'postgres', '\\x01', 'ready')"
            ),
            {"id": connection_id, "tenant": tenant},
        )
    return connection_id


def add_thread(engine: Engine, person: Person, connection_id: str, *questions: str) -> str:
    """A thread with these answered questions, stored the way /ask stores them."""
    principal = person.principal
    with tenant_transaction(engine, principal.tenant_id) as connection:
        thread = start_thread(connection, principal, connection_id, questions[0])
    for question in questions:
        add_turn(engine, person, connection_id, thread, question)
    return thread


def add_turn(
    engine: Engine, person: Person, connection_id: str, thread: str, question: str
) -> None:
    tenant = person.principal.tenant_id
    PostgresStateStore(engine, tenant).save_turn(
        connection_id, thread, Turn(question=question, sql="select 1")
    )
    turn = TurnRecord(
        question=question, standalone_question=question, outcome="answer", sql="select 1"
    )
    with tenant_transaction(engine, tenant) as connection:
        record_turn(connection, tenant, thread, turn)


def stored(engine: Engine, person: Person, thread: str) -> tuple[int, int]:
    """How many turns and how many messages the database holds for a thread."""
    with tenant_transaction(engine, person.principal.tenant_id) as connection:
        row = connection.execute(
            text(
                "select (select count(*) from conversation_turns"
                " where conversation_id = cast(:id as uuid)),"
                " (select count(*) from messages where conversation_id = cast(:id as text))"
            ),
            {"id": thread},
        ).one()
    return row[0], row[1]


def test_threads_are_listed_by_latest_activity(engine: Engine, ana: Person, pagila: str):
    films = add_thread(engine, ana, pagila, "How many films are there?")
    rentals = add_thread(engine, ana, pagila, "How many rentals were there in May 2005?")
    elsewhere = add_connection(engine, ana)
    add_thread(engine, ana, elsewhere, "How many stores are there?")

    assert ana.threads(pagila) == [rentals, films]

    add_turn(engine, ana, pagila, films, "And how many are rated PG?")

    assert ana.threads(pagila) == [films, rentals]
    page = ana.client.get(f"/v1/connections/{pagila}/conversations").json()
    first = page["conversations"][0]
    assert first.keys() == {"id", "connection_id", "title", "created_at", "last_active_at"}
    assert first["title"] == "How many films are there?"
    assert first["connection_id"] == pagila
    assert first["last_active_at"] > first["created_at"]
    assert page["next_cursor"] is None


def test_pages_cover_every_thread_once(engine: Engine, ana: Person, pagila: str):
    made = [add_thread(engine, ana, pagila, f"Question {number}?") for number in range(5)]
    # The same moment for three of them, so the id has to break the tie across a page border.
    with tenant_transaction(engine, ana.principal.tenant_id) as connection:
        connection.execute(
            text(
                "update conversations set last_active_at = '2026-12-01T10:00:00.123456Z'"
                " where id::text = any(:ids)"
            ),
            {"ids": made[:3]},
        )

    seen: list[str] = []
    sizes = []
    query: dict[str, str | int] = {"limit": 2}
    while True:
        page = ana.client.get(f"/v1/connections/{pagila}/conversations", params=query).json()
        sizes.append(len(page["conversations"]))
        seen += [thread["id"] for thread in page["conversations"]]
        if page["next_cursor"] is None:
            break
        query["cursor"] = page["next_cursor"]

    assert sizes == [2, 2, 1]
    assert seen[:2] == [made[4], made[3]]
    assert sorted(seen) == sorted(made)


def test_search_looks_in_the_title_as_plain_text(engine: Engine, ana: Person, pagila: str):
    share = add_thread(engine, ana, pagila, "Which films make up 50% of Revenue?")
    add_thread(engine, ana, pagila, "How many films are there?")

    assert ana.threads(pagila, search="revenue") == [share]
    assert ana.threads(pagila, search="50%") == [share]
    assert ana.threads(pagila, search="f_lms") == []
    assert len(ana.threads(pagila, search="")) == 2


@pytest.mark.parametrize("cursor", ["nonsense", "é", "MjAyNi0xMi0wMSB4", "bm9uZQ=="])
def test_a_made_up_cursor_is_refused(ana: Person, pagila: str, cursor: str):
    response = ana.client.get(f"/v1/connections/{pagila}/conversations", params={"cursor": cursor})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_a_thread_without_a_turn_is_not_listed_but_opens(engine: Engine, ana: Person, pagila: str):
    with tenant_transaction(engine, ana.principal.tenant_id) as connection:
        thread = start_thread(connection, ana.principal, pagila, "How many films?")

    assert ana.threads(pagila) == []
    assert ana.client.get(f"/v1/conversations/{thread}").json()["turns"] == []


def test_a_rename_keeps_the_order(engine: Engine, ana: Person, pagila: str):
    older = add_thread(engine, ana, pagila, "How many films are there?")
    newer = add_thread(engine, ana, pagila, "How many rentals were there?")

    renamed = ana.client.patch(f"/v1/conversations/{older}", json={"title": " Film counts "})

    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["title"] == "Film counts"
    assert ana.client.get(f"/v1/conversations/{older}").json()["title"] == "Film counts"
    assert ana.threads(pagila) == [newer, older]
    blank = ana.client.patch(f"/v1/conversations/{older}", json={"title": "  "})
    assert blank.status_code == 422


def test_deleting_a_thread_removes_its_messages(engine: Engine, ana: Person, pagila: str):
    gone = add_thread(engine, ana, pagila, "How many films?", "And in French?")
    kept = add_thread(engine, ana, pagila, "How many rentals?")
    assert stored(engine, ana, gone) == (2, 2)

    assert ana.client.delete(f"/v1/conversations/{gone}").status_code == 204

    assert stored(engine, ana, gone) == (0, 0)
    assert stored(engine, ana, kept) == (1, 1)
    assert ana.threads(pagila) == [kept]
    assert ana.client.get(f"/v1/conversations/{gone}").status_code == 404
    assert ana.client.delete(f"/v1/conversations/{gone}").status_code == 404


def test_a_question_that_ends_after_the_delete_leaves_nothing(
    engine: Engine, ana: Person, pagila: str
):
    thread = add_thread(engine, ana, pagila, "How many films?")
    ana.client.delete(f"/v1/conversations/{thread}")

    add_turn(engine, ana, pagila, thread, "And in French?")

    assert stored(engine, ana, thread) == (0, 0)


def test_a_long_thread_shows_its_latest_turns(engine: Engine, ana: Person, pagila: str):
    thread = add_thread(engine, ana, pagila, "Question 0?")
    record = json.dumps({"question": "q", "standalone_question": "q", "outcome": "answer"})
    with tenant_transaction(engine, ana.principal.tenant_id) as connection:
        connection.execute(
            text(
                "insert into conversation_turns (tenant_id, conversation_id, record)"
                " select :tenant, :thread, cast(:record as jsonb) from generate_series(1, 200)"
            ),
            {"tenant": ana.principal.tenant_id, "thread": thread, "record": record},
        )

    shown = ana.client.get(f"/v1/conversations/{thread}").json()

    assert shown["truncated"] is True
    assert len(shown["turns"]) == 200
    assert "Question 0?" not in [turn["question"] for turn in shown["turns"]]


def assert_out_of_reach(person: Person, thread: str) -> None:
    path = f"/v1/conversations/{thread}"
    refused = [
        person.client.get(path),
        person.client.patch(path, json={"title": "mine now"}),
        person.client.delete(path),
    ]
    unknown = person.client.get(f"/v1/conversations/{uuid4()}")

    assert [response.status_code for response in refused] == [404, 404, 404]
    # The same words as for an id that doesn't exist, so an id can't be probed.
    assert {response.text for response in refused} == {unknown.text}


@pytest.mark.parametrize("role", ["analyst", "admin"])
def test_another_member_of_the_workspace_can_not_reach_a_thread(
    services: Services, engine: Engine, ana: Person, pagila: str, role: str
):
    thread = add_thread(engine, ana, pagila, "How many films?")
    ben = sign_in(services)
    invite = ana.client.post("/v1/invites", json={"role": role}).json()["token"]
    ben.client.post("/v1/invites/accept", json={"token": invite})
    assert ben.client.get("/v1/me").json()["tenant_id"] == ana.principal.tenant_id

    # The connection is the workspace's, so the list opens; it holds only Ben's own threads.
    assert ben.threads(pagila) == []
    assert_out_of_reach(ben, thread)
    assert ana.client.get(f"/v1/conversations/{thread}").json()["title"] == "How many films?"


def test_another_workspace_can_not_reach_a_thread(
    services: Services, engine: Engine, ana: Person, pagila: str
):
    thread = add_thread(engine, ana, pagila, "How many films?")
    stranger = sign_in(services)

    listed = stranger.client.get(f"/v1/connections/{pagila}/conversations")

    assert listed.status_code == 404
    assert_out_of_reach(stranger, thread)
    assert ana.threads(pagila) == [thread]


def test_the_same_person_does_not_see_a_thread_from_another_workspace(
    services: Services, engine: Engine, ana: Person, pagila: str
):
    thread = add_thread(engine, ana, pagila, "How many films?")
    ben = sign_in(services)
    invite = ben.client.post("/v1/invites", json={"role": "admin"}).json()["token"]
    ana.client.post("/v1/invites/accept", json={"token": invite})

    assert ana.client.get(f"/v1/connections/{pagila}/conversations").status_code == 404
    assert_out_of_reach(ana, thread)


# Last: it empties conversation_turns on the way down.
def test_the_migration_keeps_the_threads_from_before(
    platform_database: PlatformUrls, engine: Engine, ana: Person, pagila: str
):
    question = "How many rentals did each store have " * 5
    thread = add_thread(engine, ana, pagila, question, "How many films?")
    empty = str(uuid4())
    engine.dispose()
    downgrade(platform_database.owner, "0002")
    with tenant_transaction(engine, ana.principal.tenant_id) as connection:
        connection.execute(
            text(
                "insert into conversations (id, tenant_id, connection_id, user_id)"
                " values (:id, :tenant, :connection, :user)"
            ),
            {
                "id": empty,
                "tenant": ana.principal.tenant_id,
                "connection": pagila,
                "user": ana.principal.user_id,
            },
        )

    engine.dispose()
    upgrade(platform_database.owner)

    assert ana.threads(pagila) == [thread]
    shown = ana.client.get(f"/v1/conversations/{thread}").json()
    assert shown["title"].startswith("How many rentals did each store have How many")
    assert len(shown["title"]) <= 80
    assert shown["last_active_at"] == shown["turns"][-1]["created_at"]
    assert [(turn["question"], turn["outcome"], turn["sql"]) for turn in shown["turns"]] == [
        (question, "answer", "select 1"),
        ("How many films?", "answer", "select 1"),
    ]
    assert ana.client.get(f"/v1/conversations/{empty}").json()["title"] == "Untitled conversation"
    with engine.connect() as connection:
        unforced = connection.execute(
            text(
                "select count(*) from pg_class where not relforcerowsecurity"
                " and relname in ('conversations', 'messages', 'conversation_turns')"
            )
        ).scalar_one()
    assert unforced == 0
