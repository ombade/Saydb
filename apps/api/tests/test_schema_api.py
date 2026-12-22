"""Viewing and editing a connection's schema, on Pagila read once for the module."""

import os
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.jobs.base import JobStatus
from dbsay.models import Relationship, TableRef
from dbsay.security.crypto import LocalKeyProvider
from dbsay_api.app import create_app
from dbsay_api.databases import LocalOpener
from dbsay_api.migrate import upgrade
from dbsay_api.platform_db import engine_for, tenant_transaction
from dbsay_api.services import Services
from dbsay_api.settings import ApiSettings
from dbsay_api.store import PostgresStateStore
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
FILM = "public.film"
_people = iter(range(13000, 14000))


@dataclass
class Workspace:
    client: TestClient
    tenant: str
    user: str
    connection: str

    @property
    def schema_url(self) -> str:
        return f"/v1/connections/{self.connection}"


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
    )


def sign_in(services: Services) -> TestClient:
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


def ingest(client: TestClient, connection: str) -> None:
    started = client.post(
        f"/v1/connections/{connection}/ingest", json={"schemas": ["public"], "confirm": True}
    )
    job_id = started.json()["job"]["id"]
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        job = client.get(f"/v1/jobs/{job_id}").json()
        if job["state"] not in {"queued", "running"}:
            assert job["state"] == "done", job["error"]
            return
        time.sleep(0.1)
    raise AssertionError("ingestion didn't finish")


@pytest.fixture(scope="module")
def pagila(services: Services) -> Workspace:
    client = sign_in(services)
    me = client.get("/v1/me").json()
    connection = add_pagila(client)
    ingest(client, connection)
    return Workspace(client, me["tenant_id"], me["user_id"], connection)


def schema(workspace: Workspace) -> dict[str, Any]:
    response = workspace.client.get(f"{workspace.schema_url}/schema")
    assert response.status_code == 200, response.text
    return response.json()


def table(found: dict[str, Any], ref: str) -> dict[str, Any]:
    return next(item for item in found["tables"] if item["ref"] == ref)


def column(found: dict[str, Any], ref: str, name: str) -> dict[str, Any]:
    return next(item for item in table(found, ref)["columns"] if item["name"] == name)


def add_inferred_link(engine: Engine, workspace: Workspace) -> Relationship:
    store = PostgresStateStore(engine, workspace.tenant)
    version = store.active_version(workspace.connection)
    assert version is not None
    link = Relationship(
        source=TableRef(schema="public", name="payment"),
        source_columns=("staff_id",),
        target=TableRef(schema="public", name="store"),
        target_columns=("manager_staff_id",),
        kind="inferred",
        confidence=0.7,
    )
    store.save_relationships(version, [*store.relationships(version), link])
    return link


def test_an_admin_sees_every_table_with_values_and_flags(pagila: Workspace):
    found = schema(pagila)

    assert len(found["tables"]) > 20
    assert column(found, FILM, "rating")["distinct_values"] == ["G", "NC-17", "PG", "PG-13", "R"]
    assert column(found, "public.customer", "email")["pii"] != "none"
    assert column(found, "public.customer", "email")["distinct_values"] is None
    declared = [link for link in found["relationships"] if link["kind"] == "declared"]
    assert {"source": FILM, "target": "public.language"}.items() <= next(
        link for link in declared if link["source"] == FILM
    ).items()


def test_edits_survive_a_refresh(engine: Engine, pagila: Workspace):
    description = "One row per film in the catalogue, with its rental terms."
    edited = pagila.client.patch(
        f"{pagila.schema_url}/tables/{FILM}", json={"description": description}
    )
    link = add_inferred_link(engine, pagila)
    link_id = next(
        item["id"] for item in schema(pagila)["relationships"] if item["kind"] == "inferred"
    )
    # Pagila's values don't suggest this link, so only the admin's confirmation can keep it.
    confirmed = pagila.client.patch(
        f"{pagila.schema_url}/relationships/{link_id}", json={"confirmed": True}
    )
    before = schema(pagila)["version"]

    ingest(pagila.client, pagila.connection)

    after = schema(pagila)
    assert edited.status_code == 200, edited.text
    assert confirmed.json()["confirmed"] is True
    assert after["version"] != before
    assert table(after, FILM)["description"] == description
    assert table(after, FILM)["description_source"] == "user"
    kept = [item for item in after["relationships"] if item["id"] == link_id]
    assert [item["confirmed"] for item in kept] == [True]
    assert link.source.name == "payment"


def test_an_edited_description_is_searchable_at_once(engine: Engine, pagila: Workspace):
    pagila.client.patch(
        f"{pagila.schema_url}/tables/public.actor", json={"description": "Performers credited."}
    )
    store = PostgresStateStore(engine, pagila.tenant)
    version = store.active_version(pagila.connection)
    assert version is not None

    hits = store.keyword_search(version, "performers credited", 3, ["table"])

    assert hits
    assert hits[0].chunk.ref == "public.actor"


def test_a_column_marked_personal_loses_its_values(engine: Engine, pagila: Workspace):
    response = pagila.client.patch(
        f"{pagila.schema_url}/tables/{FILM}", json={"pii": {"rating": "confirmed"}}
    )

    assert response.status_code == 200, response.text
    found = schema(pagila)
    assert column(found, FILM, "rating") == {**column(found, FILM, "rating"), "pii": "confirmed"}
    assert column(found, FILM, "rating")["distinct_values"] is None
    store = PostgresStateStore(engine, pagila.tenant)
    version = store.active_version(pagila.connection)
    assert version is not None
    stored = next(t for t in store.tables(version) if str(t.ref) == FILM)
    assert next(c for c in stored.columns if c.name == "rating").distinct_values is None
    pagila.client.patch(f"{pagila.schema_url}/tables/{FILM}", json={"pii": {"rating": "none"}})


def test_unknown_tables_columns_and_relationships(pagila: Workspace):
    unknown_column = pagila.client.patch(
        f"{pagila.schema_url}/tables/{FILM}", json={"pii": {"no_such": "confirmed"}}
    )
    unknown_table = pagila.client.patch(
        f"{pagila.schema_url}/tables/public.nothing", json={"description": "x"}
    )
    unknown_link = pagila.client.patch(
        f"{pagila.schema_url}/relationships/0000", json={"confirmed": True}
    )

    assert unknown_column.status_code == 422
    assert unknown_column.json()["error"]["code"] == "invalid_request"
    assert unknown_table.status_code == 404
    assert unknown_link.status_code == 404


def test_a_declared_relationship_can_not_be_removed(pagila: Workspace):
    declared = next(item for item in schema(pagila)["relationships"] if item["kind"] == "declared")

    response = pagila.client.patch(
        f"{pagila.schema_url}/relationships/{declared['id']}", json={"confirmed": False}
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_an_analyst_sees_only_tables_granted_to_them(engine: Engine, services: Services):
    client = sign_in(services)
    me = client.get("/v1/me").json()
    connection = add_pagila(client)
    ingest(client, connection)
    with tenant_transaction(engine, me["tenant_id"]) as transaction:
        transaction.execute(
            text("update memberships set role = 'analyst' where user_id = :user"),
            {"user": me["user_id"]},
        )
    analyst = Workspace(client, me["tenant_id"], me["user_id"], connection)

    nothing = schema(analyst)
    with tenant_transaction(engine, me["tenant_id"]) as transaction:
        transaction.execute(
            text(
                "insert into table_permissions (tenant_id, connection_id, user_id, table_ref)"
                " values (:tenant, :connection, :user, 'public.film')"
            ),
            {"tenant": me["tenant_id"], "connection": connection, "user": me["user_id"]},
        )
    film_only = schema(analyst)
    edit = client.patch(f"/v1/connections/{connection}/tables/{FILM}", json={"description": "x"})

    assert nothing["tables"] == []
    assert [item["ref"] for item in film_only["tables"]] == [FILM]
    assert film_only["relationships"] == []  # film -> language would show a hidden table
    assert edit.status_code == 403


def test_edits_wait_while_a_refresh_runs(engine: Engine, pagila: Workspace):
    now = datetime.now(UTC)
    running = JobStatus(
        id="refresh-running",
        connection_id=pagila.connection,
        kind=INGEST,
        state="running",
        created_at=now,
        updated_at=now,
    )
    store = PostgresStateStore(engine, pagila.tenant)
    store.save_job(running)

    response = pagila.client.patch(
        f"{pagila.schema_url}/tables/{FILM}", json={"description": "Changed mid-refresh."}
    )
    store.save_job(running.model_copy(update={"state": "done"}))

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ingestion_incomplete"


def test_a_connection_not_read_yet_has_no_schema(services: Services):
    client = sign_in(services)
    connection = add_pagila(client)

    response = client.get(f"/v1/connections/{connection}/schema")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ingestion_incomplete"
