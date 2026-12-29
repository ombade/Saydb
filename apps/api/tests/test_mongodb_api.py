"""A MongoDB connection through the API, with every call to the database made by a real executor
worker: connect, read the schema, ask, and approve and run a write."""

import json
import os
import secrets
import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import Any

import pytest
from celery.contrib.testing.worker import start_worker
from dbsay.config import EgressConfig, LLMConfig
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.evals.local import connect_mongodb, load_settings
from dbsay.llm import FakeLLMClient, LLMResponse, ToolCall
from dbsay.security.crypto import LocalKeyProvider
from dbsay_api.app import create_app
from dbsay_api.databases import RemoteOpener
from dbsay_api.migrate import upgrade
from dbsay_api.platform_db import engine_for, tenant_transaction
from dbsay_api.services import Services
from dbsay_api.settings import ApiSettings
from dbsay_api.worker.celery_app import WorkerContext, make_celery
from dbsay_api.worker.ingestion import INGEST, Ingestion
from dbsay_api.worker.jobs import JobRunners
from fastapi.testclient import TestClient
from platform_urls import PlatformUrls
from pydantic import SecretStr
from redis import Redis
from sqlalchemy import Engine, text
from worker_support import redis_url

pytestmark = pytest.mark.integration

HEADERS = {"x-requested-with": "dbsay"}
KEYS = LocalKeyProvider(os.urandom(32))
MODEL = LLMConfig(base_url="https://llm.example/v1", api_key=SecretStr("unused"), model="scripted")
CUSTOMERS = [
    {"_id": 1, "name": {"first": "Mary"}, "city": "Pune", "visits": 1},
    {"_id": 2, "name": {"first": "Ravi"}, "city": "Pune", "visits": 1},
    {"_id": 3, "name": {"first": "Li"}, "city": "Oslo", "visits": 1},
]
STAFF = [{"_id": 1, "name": "Ana"}]
Event = tuple[str, Any]
_people = iter(range(29000, 30000))


@dataclass(frozen=True)
class Database:
    name: str
    read_dsn: str
    write_dsn: str

    def visits(self) -> list[int]:
        with connect_mongodb(load_settings(), "admin") as admin:
            return [each["visits"] for each in admin[self.name].customers.find().sort("_id")]


@pytest.fixture(scope="module")
def database() -> Iterator[Database]:
    """A throwaway database with a read user and a write user of its own."""
    settings = load_settings()
    name = f"dbsay_api_test_{secrets.token_hex(6)}"
    password = secrets.token_hex(8)
    actions = ["find", "insert", "update", "remove"]
    rights = [{"resource": {"db": name, "collection": ""}, "actions": actions}]
    roles: dict[str, Any] = {"read": {"role": "read", "db": name}, "write": f"{name}_writer"}

    def dsn(use: str) -> str:
        host = f"127.0.0.1:{settings.ports['mongo']}"
        return f"mongodb://{name}_{use}:{password}@{host}/{name}?authSource=admin"

    with connect_mongodb(settings, "admin") as admin:
        admin.admin.command("createRole", f"{name}_writer", privileges=rights, roles=[])
        for use, role in roles.items():
            admin.admin.command("createUser", f"{name}_{use}", pwd=password, roles=[role])
        try:
            admin[name].staff.insert_many(STAFF)
            yield Database(name, dsn("read"), dsn("write"))
        finally:
            admin.drop_database(name)
            for use in roles:
                admin.admin.command("dropUser", f"{name}_{use}")
            admin.admin.command("dropRole", f"{name}_writer")


@pytest.fixture(autouse=True)
def customers(database: Database) -> None:
    with connect_mongodb(load_settings(), "admin") as admin:
        admin[database.name].customers.delete_many({})
        admin[database.name].customers.insert_many(CUSTOMERS)


@pytest.fixture(scope="module")
def engine(platform_database: PlatformUrls) -> Iterator[Engine]:
    upgrade(platform_database.owner)
    engine = engine_for(platform_database.app)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def services(engine: Engine) -> Iterator[Services]:
    egress = EgressConfig(
        allow_cidrs=("127.0.0.1/32",),
        allowed_ports=(load_settings().ports["mongo"],),
        require_tls=False,
    )
    redis = Redis.from_url(redis_url())
    app = make_celery(redis_url())
    app.context = WorkerContext(redis=redis, keys=KEYS, egress=egress)
    databases = RemoteOpener(app, redis)
    embedder = FakeEmbedder()
    with start_worker(
        app, queues=["executor"], pool="threads", concurrency=2, perform_ping_check=False
    ):
        yield Services(
            settings=ApiSettings(jwt_secret=SecretStr("s" * 40), test_login=True),
            engine=engine,
            keys=KEYS,
            databases=databases,
            jobs=JobRunners(engine, {INGEST: Ingestion(databases, engine, embedder)}, None),
            embedder=embedder,
            llm_config=MODEL,
        )


@dataclass(frozen=True)
class Team:
    services: Services
    admin: TestClient
    analyst: TestClient
    analyst_id: str
    connection: str

    def ask(self, client: TestClient, question: str, submitted: dict[str, Any]) -> list[Event]:
        """The events of the answer, from a model that submits `submitted`."""
        arguments = json.dumps({**submitted, "explanation": "As asked."})
        call = ToolCall(id="c1", name="submit_pipeline", arguments=arguments)
        complete = json.dumps({"status": "complete", "assumptions": []})
        model = FakeLLMClient([complete, LLMResponse(tool_calls=(call,))])
        scripted = TestClient(
            create_app(services=replace(self.services, llm=model)),
            headers=HEADERS,
            cookies=client.cookies,
        )
        events: list[Event] = []
        path = f"/v1/connections/{self.connection}/ask"
        with scripted.stream("POST", path, json={"question": question}) as response:
            name = ""
            for line in response.iter_lines():
                if line.startswith("event: "):
                    name = line.removeprefix("event: ")
                elif line.startswith("data: "):
                    events.append((name, json.loads(line.removeprefix("data: "))))
        return events

    def grant(self, *collections: str) -> None:
        granted = self.admin.put(
            f"/v1/connections/{self.connection}/permissions",
            json={"user_id": self.analyst_id, "tables": list(collections)},
        )
        assert granted.status_code == 200, granted.text


def sign_in(services: Services) -> TestClient:
    client = TestClient(create_app(services=services), headers=HEADERS)
    person = next(_people)
    client.post("/v1/auth/test-login", json={"github_id": person, "login": f"p{person}"})
    return client


@pytest.fixture(scope="module")
def team(engine: Engine, services: Services, database: Database) -> Team:
    with connect_mongodb(load_settings(), "admin") as mongo:
        mongo[database.name].customers.insert_many(CUSTOMERS)
    admin, analyst = sign_in(services), sign_in(services)
    tenant = admin.get("/v1/me").json()["tenant_id"]
    analyst_id = analyst.get("/v1/me").json()["user_id"]
    with tenant_transaction(engine, tenant) as connection:
        connection.execute(
            text("insert into memberships (tenant_id, user_id, role) values (:t, :u, 'analyst')"),
            {"t": tenant, "u": analyst_id},
        )
    analyst.post("/v1/auth/tenant", json={"tenant_id": tenant})
    body = {
        "name": "shop",
        "read_dsn": database.read_dsn,
        "write_dsn": database.write_dsn,
        "write_policy": "second_person",
    }
    created = admin.post("/v1/connections", json=body)
    assert created.status_code == 201, created.text
    assert created.json()["dialect"] == "mongodb"
    assert created.json()["status"] == "ready", created.json()["warnings"]
    team = Team(services, admin, analyst, analyst_id, created.json()["id"])
    path = f"/v1/connections/{team.connection}/ingest"
    job = admin.post(path, json={"confirm": True}).json()["job"]
    deadline = time.monotonic() + 60
    while (status := admin.get(f"/v1/jobs/{job['id']}").json())["state"] in {"queued", "running"}:
        assert time.monotonic() < deadline
        time.sleep(0.1)
    assert status["state"] == "done", status
    return team


PER_CITY = {
    "collection": "customers",
    "pipeline": [
        {"$group": {"_id": "$city", "customers": {"$sum": 1}}},
        {"$sort": {"_id": 1}},
        {"$project": {"_id": 0, "city": "$_id", "customers": 1}},
    ],
}
# Running twice would add 2, so the value shows how many times it ran.
VISIT = {
    "collection": "customers",
    "update_many": {"filter": {"_id": 3}, "update": {"$inc": {"visits": 1}}},
}


def key() -> dict[str, str]:
    return {"idempotency-key": secrets.token_hex(8)}


def test_testing_a_connection_stores_nothing(team: Team, database: Database):
    before = team.admin.get("/v1/connections").json()
    body = {"name": "again", "read_dsn": database.write_dsn}
    checked = team.admin.post("/v1/connections/check", json=body)
    assert checked.status_code == 200, checked.text
    assert checked.json()["dialect"] == "mongodb"
    assert checked.json()["database"] == database.name
    assert not checked.json()["privileges"]["safe"]
    assert team.admin.get("/v1/connections").json() == before


def test_a_question_is_answered(team: Team, database: Database):
    sent = json.dumps(team.ask(team.admin, "How many customers per city?", PER_CITY))
    assert '"Oslo"' in sent
    assert database.read_dsn not in sent


def test_a_typed_pipeline_runs_and_a_write_is_refused(team: Team, database: Database):
    path = f"/v1/connections/{team.connection}/sql"
    ran = team.admin.post(path, json={"sql": json.dumps(PER_CITY)})
    assert ran.status_code == 200, ran.text
    assert "Oslo" in ran.text
    again = team.admin.post(path, json={"sql": ran.json()["sql"]})
    assert again.json()["rows"] == ran.json()["rows"]
    for refused in (json.dumps(VISIT), "select 1", "[]"):
        answer = team.admin.post(path, json={"sql": refused})
        assert answer.status_code == 422, refused
        assert answer.json()["error"]["code"] == "guard_rejected"
    assert database.visits() == [1, 1, 1]
    team.grant(f"{database.name}.staff")
    assert team.analyst.post(path, json={"sql": json.dumps(PER_CITY)}).status_code == 422


def test_dashboards_say_they_need_a_sql_database(team: Team):
    new = {"connection_id": team.connection, "title": "Shop", "charts": []}
    scripted = create_app(services=replace(team.services, llm=FakeLLMClient([])))
    client = TestClient(scripted, headers=HEADERS, cookies=team.admin.cookies)
    plan = f"/v1/connections/{team.connection}/dashboards/plan"
    for refused in (
        client.post("/v1/dashboards", json=new),
        client.post(plan, json={"request": "Sales for the CEO"}),
    ):
        assert refused.status_code == 422, refused.text
        assert "MongoDB" in refused.json()["error"]["message"]


def test_an_analyst_only_reads_granted_collections(team: Team, database: Database):
    team.grant(f"{database.name}.staff")
    refused = team.ask(team.analyst, "How many customers per city?", PER_CITY)
    assert '"Oslo"' not in json.dumps(refused)
    team.grant(f"{database.name}.customers")
    answered = team.ask(team.analyst, "How many customers per city?", PER_CITY)
    assert '"Oslo"' in json.dumps(answered)


def test_a_write_needs_a_second_person_and_runs_once(team: Team, database: Database):
    name, proposal = team.ask(team.admin, "Add a visit for Li", VISIT)[-1]
    assert name == "write_proposal", proposal
    path = f"/v1/writes/{proposal['write_request_id']}"
    approval = {"sql_hash": proposal["sql_hash"]}
    assert team.admin.post(f"{path}/approve", json=approval).status_code == 403

    team.grant(f"{database.name}.staff")
    assert team.analyst.get(path).status_code == 404
    team.grant(f"{database.name}.customers")
    assert team.analyst.get(path).status_code == 200
    approved = team.analyst.post(f"{path}/approve", json=approval)
    assert approved.status_code == 200, approved.text

    first = team.admin.post(f"{path}/execute", headers=key())
    again = team.admin.post(f"{path}/execute", headers=key())
    assert first.json()["state"] == "executed", first.text
    assert again.json() == first.json()
    assert database.visits() == [1, 1, 2]


def test_a_hint_names_its_collection(team: Team):
    path = f"/v1/connections/{team.connection}/glossary"
    term = {"term": "Local", "definition": "A customer in Pune."}
    for hint in ('{"city": "Pune"}', "customers: city = 'Pune'", "customers"):
        refused = team.admin.post(path, json={**term, "sql_hint": hint})
        assert refused.status_code == 422, hint
        assert "collection" in refused.json()["error"]["message"]
    saved = team.admin.post(path, json={**term, "sql_hint": 'customers: {"city": "Pune"}'})
    assert saved.status_code in {200, 201}, saved.text
