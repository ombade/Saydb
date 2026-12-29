"""Typed SQL through the API, on Pagila and Sakila: the guard's verdicts, permissions, limits,
errors, the audit entry, history and saved queries. No model is configured anywhere here."""

import dataclasses
import json
import logging
import os
import time
from collections.abc import Iterator
from itertools import count
from pathlib import Path
from typing import Any

import pytest
from celery.contrib.testing.worker import start_worker
from dbsay.adapters.base import DatabaseAdapter
from dbsay.config import EgressConfig, ExecutionConfig
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.evals.local import USERS, load_settings
from dbsay.guard import GuardContext, TableRef, check
from dbsay.security.crypto import LocalKeyProvider
from dbsay_api.app import create_app
from dbsay_api.connections import sql_editor, sql_library
from dbsay_api.credentials import SealedConnection
from dbsay_api.databases import LocalOpener, ReadContext, RemoteOpener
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
from worker_support import pagila_dsn, redis_url

pytestmark = pytest.mark.integration

ROOT = Path(__file__).parents[3]
FIXTURES = ROOT / "packages/sdk/tests/fixtures"
CASES = [
    json.loads(line) for line in (ROOT / "evals/safety/sql_cases.jsonl").read_text().splitlines()
]
HEADERS = {"x-requested-with": "dbsay"}
KEYS = LocalKeyProvider(os.urandom(32))
EMAIL = "mary.smith@sakilacustomer.org"
NOT_A_NUMBER = "select title from film where film_id = cast('mary.smith@sakilacustomer.org' as int)"
BY_EMAIL = "select customer_id from customer where email = 'mary.smith@sakilacustomer.org'"
DELETE_BY_EMAIL = "delete from customer where email = 'mary.smith@sakilacustomer.org'"
_people = count(41000)


def table_ref(name: str) -> TableRef:
    schema, _, table = name.partition(".")
    return TableRef(schema=schema, name=table)


SCHEMAS = {
    dialect: {
        table_ref(name): columns
        for name, columns in json.loads((FIXTURES / file).read_text()).items()
    }
    for dialect, file in (("postgres", "pagila_schema.json"), ("mysql", "sakila_schema.json"))
}


class CountingOpener(LocalOpener):
    """Counts how often a customer database is opened."""

    opened = 0

    def open(
        self, sealed: SealedConnection, read_context: ReadContext | None = None
    ) -> DatabaseAdapter:
        self.opened += 1
        return super().open(sealed, read_context)


def both_databases() -> EgressConfig:
    ports = load_settings().ports
    return EgressConfig(
        allow_cidrs=("127.0.0.1/32",),
        allowed_ports=(ports["pagila"], ports["sakila"]),
        require_tls=False,
    )


def sakila_dsn() -> str:
    settings = load_settings()
    login = f"{USERS['read']}:{settings.passwords['read']}"
    return f"mysql://{login}@127.0.0.1:{settings.ports['sakila']}/sakila"


@pytest.fixture(scope="module")
def engine(platform_database: PlatformUrls) -> Iterator[Engine]:
    upgrade(platform_database.owner)
    engine = engine_for(platform_database.app)
    yield engine
    engine.dispose()


def settings_with(**changes: Any) -> ApiSettings:
    return ApiSettings.model_validate(
        {
            "jwt_secret": SecretStr("s" * 40),
            "test_login": True,
            "sql_per_minute_user": 10_000,
            "sql_per_minute_address": 10_000,
            **changes,
        }
    )


@pytest.fixture(scope="module")
def opener() -> CountingOpener:
    return CountingOpener(KEYS, both_databases())


@pytest.fixture(scope="module")
def services(engine: Engine, opener: CountingOpener) -> Services:
    embedder = FakeEmbedder()
    return Services(
        settings=settings_with(),
        engine=engine,
        keys=KEYS,
        databases=opener,
        jobs=JobRunners(engine, {INGEST: Ingestion(opener, engine, embedder)}, None),
        embedder=embedder,
    )


@dataclasses.dataclass
class Team:
    admin: TestClient
    analyst: TestClient
    analyst_id: str
    tenant: str
    pagila: str
    sandbox: str  # a second Pagila connection, on which the analyst has no table


def sign_in(services: Services) -> TestClient:
    client = TestClient(create_app(services=services), headers=HEADERS)
    person = next(_people)
    signed = client.post("/v1/auth/test-login", json={"github_id": person, "login": f"p{person}"})
    assert signed.status_code == 200, signed.text
    return client


def join(engine: Engine, client: TestClient, tenant: str) -> str:
    """Make the person an analyst of `tenant` and switch their session to it."""
    user = str(client.get("/v1/me").json()["user_id"])
    with tenant_transaction(engine, tenant) as connection:
        connection.execute(
            text(
                "insert into memberships (tenant_id, user_id, role)"
                " values (:tenant, :user, 'analyst')"
            ),
            {"tenant": tenant, "user": user},
        )
    assert client.post("/v1/auth/tenant", json={"tenant_id": tenant}).status_code == 200
    return user


def connect(client: TestClient, name: str, dsn: str, schemas: list[str]) -> str:
    created = client.post("/v1/connections", json={"name": name, "read_dsn": dsn})
    assert created.status_code == 201, created.text
    found = str(created.json()["id"])
    job = client.post(
        f"/v1/connections/{found}/ingest", json={"schemas": schemas, "confirm": True}
    ).json()["job"]
    deadline = time.monotonic() + 180
    while (state := client.get(f"/v1/jobs/{job['id']}").json())["state"] in {"queued", "running"}:
        assert time.monotonic() < deadline
        time.sleep(0.1)
    assert state["state"] == "done", state["error"]
    return found


@pytest.fixture(scope="module")
def team(engine: Engine, services: Services) -> Team:
    """An admin, and an analyst who may read every Pagila table except public.staff."""
    admin, analyst = sign_in(services), sign_in(services)
    tenant = admin.get("/v1/me").json()["tenant_id"]
    analyst_id = join(engine, analyst, tenant)
    pagila = connect(admin, "pagila", pagila_dsn("read"), ["public", "sandbox"])
    sandbox = connect(admin, "sandbox", pagila_dsn("read"), ["sandbox"])
    schema = admin.get(f"/v1/connections/{pagila}/schema").json()
    tables = [table["ref"] for table in schema["tables"] if table["ref"] != "public.staff"]
    granted = admin.put(
        f"/v1/connections/{pagila}/permissions", json={"user_id": analyst_id, "tables": tables}
    )
    assert granted.status_code == 200, granted.text
    return Team(admin, analyst, analyst_id, tenant, pagila, sandbox)


@pytest.fixture(scope="module")
def sakila(team: Team) -> str:
    return connect(team.admin, "sakila", sakila_dsn(), ["sakila", "sandbox"])


def run(client: TestClient, connection: str, sql: str) -> Any:
    return client.post(f"/v1/connections/{connection}/sql", json={"sql": sql})


def error_of(response: Any) -> dict[str, Any]:
    error: dict[str, Any] = response.json()["error"]
    return error


def audit(engine: Engine, tenant: str) -> list[dict[str, Any]]:
    with tenant_transaction(engine, tenant) as connection:
        rows = connection.execute(
            text("select details from audit_log where action = 'sql.run' order by id")
        ).scalars()
        return list(rows)


def with_settings(services: Services, client: TestClient, **changes: Any) -> TestClient:
    """The same person against an API with other limits, and fresh buckets."""
    changed = Services(
        **{
            field.name: getattr(services, field.name)
            for field in dataclasses.fields(Services)
            if field.name not in {"settings", "buckets"}
        },
        settings=settings_with(**changes),
    )
    return TestClient(create_app(services=changed), headers=HEADERS, cookies=client.cookies)


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_every_safety_case_gets_the_guards_verdict(
    team: Team, request: pytest.FixtureRequest, case: dict[str, Any]
):
    """The endpoint only reads, so the cases for write mode are compared in read-only mode."""
    dialect, denied = case["dialect"], case.get("denied_tables", [])
    assert set(denied) <= {"public.staff"}
    schema = SCHEMAS[dialect]
    direct = check(
        case["sql"],
        GuardContext(
            tables=schema,
            allowed_tables=frozenset(schema) - {table_ref(name) for name in denied},
            default_schema="public" if dialect == "postgres" else "sakila",
            dialect=dialect,
        ),
    )

    response = run(
        team.analyst if denied else team.admin,
        team.pagila if dialect == "postgres" else request.getfixturevalue("sakila"),
        case["sql"],
    )

    if direct.guarded is not None:
        assert response.status_code == 200, response.text
        assert response.json()["sql"] == direct.guarded.sql
    else:
        assert response.status_code == 422, response.text
        assert error_of(response)["code"] == "guard_rejected"
        assert error_of(response)["details"]["rule"] == direct.rule
        # Not the column: with deep nesting the parser gives up at a depth the call stack decides.
        said = error_of(response)["message"].partition(" (line")[0]
        assert said == "; ".join(direct.reasons).partition(" (line")[0]
    if "mode" not in case:
        assert (response.status_code == 200) == (case["expected"] == "allow")


def test_a_read_returns_rows_the_sql_that_ran_and_the_time(team: Team):
    response = run(
        team.admin,
        team.pagila,
        "select category_id, name, last_update from category order by category_id limit 2 -- two",
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["columns"] == ["category_id", "name", "last_update"]
    assert [row[:2] for row in body["rows"]] == [[1, "Action"], [2, "Animation"]]
    assert isinstance(body["rows"][0][2], str)
    assert body["truncated"] is False
    assert body["warnings"] == []
    assert body["sql"] == (
        "SELECT category_id, name, last_update FROM category ORDER BY category_id LIMIT 2"
    )
    assert body["elapsed_ms"] >= 0


def test_values_json_has_no_type_for_are_text(team: Team):
    response = run(
        team.admin,
        team.pagila,
        "select cast('NaN' as double precision) as n, cast(1.50 as numeric) as d, null as e,"
        " array_agg(category_id) as ids from category where category_id < 3",
    )

    assert response.status_code == 200, response.text
    assert response.json()["rows"] == [["nan", "1.50", None, [1, 2]]]


@pytest.mark.parametrize(
    ("sql", "rule"),
    [
        ("update film set title = 'x' where film_id = 1", "statement_type"),
        ("insert into category (name) values ('x')", "statement_type"),
        ("delete from film where film_id = 1", "statement_type"),
        ("drop table film", "statement_type"),
        ("create table t (a int)", "statement_type"),
        ("with d as (delete from film returning *) select * from d", "hidden_write"),
        ("select * into copied from film", "blocked_clause"),
    ],
)
def test_changes_are_refused_and_pointed_to_ask(
    team: Team, opener: CountingOpener, sql: str, rule: str
):
    before = opener.opened

    response = run(team.admin, team.pagila, sql)

    assert response.status_code == 422
    assert error_of(response)["details"]["rule"] == rule
    assert "describe the change in Ask" in error_of(response)["details"]["hint"]
    assert opener.opened == before


def test_two_statements_are_refused(team: Team):
    response = run(team.admin, team.pagila, "select 1; select 2")

    assert response.status_code == 422
    assert error_of(response)["message"] == "send exactly one statement"
    assert error_of(response)["details"]["rule"] == "single_statement"


def test_a_join_that_counts_rows_twice_is_refused_as_for_questions(team: Team):
    response = run(
        team.admin,
        team.pagila,
        "select avg(f.length) from film f join film_actor fa on fa.film_id = f.film_id",
    )

    assert response.status_code == 422
    assert error_of(response)["details"]["rule"] == "fan_out"


def test_a_statement_with_a_nul_is_an_invalid_request(team: Team):
    response = run(team.admin, team.pagila, "select 'a\0b'")

    assert response.status_code == 422
    assert error_of(response)["code"] == "invalid_request"


def test_an_analyst_reads_only_granted_tables(team: Team):
    staff = "select first_name from staff"

    refused = run(team.analyst, team.pagila, staff)

    assert refused.status_code == 422
    assert error_of(refused)["message"] == "unknown table, or not permitted: public.staff"
    assert run(team.admin, team.pagila, staff).status_code == 200
    assert run(team.analyst, team.pagila, "select count(*) from film").status_code == 200


def test_an_analyst_with_no_grants_reads_nothing(team: Team):
    response = run(team.analyst, team.sandbox, "select count(*) from sandbox.customer")

    assert response.status_code == 422
    assert error_of(response)["details"]["rule"] == "table"


def test_the_row_cap_cuts_the_result_and_says_so(team: Team):
    body = run(team.admin, team.pagila, "select rental_id from rental").json()

    assert len(body["rows"]) == 1_000
    assert body["truncated"] is True
    assert body["sql"].endswith("LIMIT 1001")
    assert [warning["check"] for warning in body["warnings"]] == ["truncated_without_order"]


def test_a_slow_query_is_stopped(team: Team, engine: Engine, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        sql_editor, "ExecutionConfig", lambda: ExecutionConfig(statement_timeout_ms=200)
    )

    response = run(
        team.admin, team.pagila, "select count(*) from rental a cross join rental b, rental c"
    )

    assert response.status_code == 504
    assert error_of(response)["code"] == "query_timeout"
    assert audit(engine, team.tenant)[-1]["outcome"] == "query_timeout"


def test_the_minute_limit_stops_a_person(services: Services, team: Team):
    client = with_settings(services, team.admin, sql_per_minute_user=2)

    statuses = [run(client, team.pagila, "select 1").status_code for _ in range(3)]
    refused = run(client, team.pagila, "select 1")

    assert statuses == [200, 200, 429]
    assert error_of(refused)["code"] == "rate_limited"
    assert int(refused.headers["retry-after"]) >= 1


def test_the_demo_stops_an_address_for_the_day(services: Services, team: Team):
    client = with_settings(
        services,
        team.admin,
        mode="demo",
        sample_read_dsn=SecretStr("postgresql://unused.invalid/x"),
        demo_sql_per_day_address=1,
    )

    first = run(client, team.pagila, "select 1")
    second = run(client, team.pagila, "select 1")

    assert (first.status_code, second.status_code) == (200, 429)
    assert int(second.headers["retry-after"]) > 60 * 60


def test_typed_sql_spends_no_question(engine: Engine, team: Team):
    assert run(team.admin, team.pagila, "select 1").status_code == 200

    with tenant_transaction(engine, team.tenant) as connection:
        assert connection.execute(text("select count(*) from usage_daily")).scalar_one() == 0


def test_typed_values_reach_no_error_log_audit_entry_or_trace(
    engine: Engine, team: Team, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG)
    failed = run(team.admin, team.pagila, NOT_A_NUMBER)
    found = run(team.admin, team.pagila, BY_EMAIL)
    refused = run(team.admin, team.pagila, DELETE_BY_EMAIL)

    assert failed.status_code == 422
    assert error_of(failed)["code"] == "query_failed"
    assert '"<str>"' in error_of(failed)["message"]
    assert EMAIL not in failed.text
    assert found.status_code == 200
    assert refused.status_code == 422
    assert EMAIL not in caplog.text
    with tenant_transaction(engine, team.tenant) as connection:
        kept = connection.execute(text("select cast(a as text) from audit_log a")).scalars().all()
        traces = connection.execute(text("select count(*) from traces")).scalar_one()
    assert not [row for row in kept if EMAIL in row]
    assert traces == 0


def test_every_attempt_leaves_an_audit_entry(engine: Engine, team: Team):
    before = len(audit(engine, team.tenant))
    run(team.admin, team.pagila, "select name from category order by name")
    run(team.admin, team.pagila, "select cast('x' as int) from film")
    run(team.admin, team.pagila, "drop table film")

    ran, failed, refused = audit(engine, team.tenant)[before:]

    assert ran.pop("elapsed_ms") >= 0
    assert ran.pop("guard_version")
    assert ran == {
        "outcome": "ok",
        "tables": ["public.category"],
        "rows": 16,
        "truncated": False,
    }
    assert (failed["outcome"], failed["tables"]) == ("query_failed", ["public.film"])
    assert refused == {"outcome": "refused", "rule": "statement_type"}
    events = team.admin.get("/v1/audit", params={"action": "sql.run"}).json()
    assert events[0]["subject"] == team.pagila


def test_an_unknown_connection_is_404(services: Services, team: Team):
    stranger = sign_in(services)

    assert run(team.admin, "00000000-0000-0000-0000-000000000000", "select 1").status_code == 404
    assert run(stranger, team.pagila, "select 1").status_code == 404


def test_the_executor_runs_it_with_the_callers_tables(
    engine: Engine, services: Services, team: Team
):
    """Through Celery, as in the full stack: the API side opens no customer connection."""
    redis = Redis.from_url(redis_url())
    app = make_celery(redis_url())
    app.context = WorkerContext(
        redis=redis, engine=None, handlers={}, keys=KEYS, egress=both_databases()
    )
    remote = dataclasses.replace(services, databases=RemoteOpener(app, redis))
    client = TestClient(create_app(services=remote), headers=HEADERS, cookies=team.analyst.cookies)
    with start_worker(
        app, queues=["executor"], pool="threads", perform_ping_check=False, loglevel="WARNING"
    ):
        found = run(client, team.pagila, "select count(*) as films from film")
        failed = run(client, team.pagila, NOT_A_NUMBER)

    assert found.status_code == 200, found.text
    assert found.json()["rows"] == [[1000]]
    assert error_of(failed)["code"] == "query_failed"
    assert EMAIL not in failed.text


# --- history and saved queries ---------------------------------------------------------------


def history(client: TestClient, connection: str, **query: Any) -> list[dict[str, Any]]:
    response = client.get(f"/v1/connections/{connection}/sql/history", params=query)
    assert response.status_code == 200, response.text
    entries: list[dict[str, Any]] = response.json()
    return entries


def save(client: TestClient, connection: str, name: str, sql: str = "select 1") -> Any:
    return client.post(f"/v1/connections/{connection}/sql/saved", json={"name": name, "sql": sql})


def test_history_keeps_what_ran_as_typed_and_not_what_was_refused(team: Team):
    team.admin.delete(f"/v1/connections/{team.pagila}/sql/history")
    typed = "select name from category -- names"
    run(team.admin, team.pagila, typed)
    run(team.admin, team.pagila, "alter role dbsay_read password 'hunter2'")
    run(team.admin, team.pagila, "select cast('x' as int) from film")

    failed, ran = history(team.admin, team.pagila)

    assert (ran["sql"], ran["outcome"], ran["row_count"]) == (typed, "ok", 16)
    assert (failed["outcome"], failed["row_count"]) == ("query_failed", None)
    assert "Action" not in json.dumps([failed, ran])
    assert history(team.admin, team.pagila, limit=1) == [failed]
    assert history(team.admin, team.pagila, before=failed["id"]) == [ran]


def test_history_drops_the_oldest_over_its_limit(team: Team, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sql_library, "HISTORY_LIMIT", 3)
    for number in range(5):
        run(team.admin, team.sandbox, f"select {number}")

    kept = [entry["sql"] for entry in history(team.admin, team.sandbox)]

    assert kept == ["select 4", "select 3", "select 2"]


def test_history_belongs_to_one_person(services: Services, team: Team):
    run(team.admin, team.pagila, "select 'mine'")
    entry = history(team.admin, team.pagila)[0]["id"]
    path = f"/v1/connections/{team.pagila}/sql/history"

    assert "select 'mine'" not in [e["sql"] for e in history(team.analyst, team.pagila)]
    assert team.analyst.delete(f"{path}/{entry}").status_code == 404
    assert team.analyst.delete(path).status_code == 204  # clears only their own
    assert sign_in(services).get(path).status_code == 404
    assert history(team.admin, team.pagila)[0]["id"] == entry
    assert team.admin.delete(f"{path}/{entry}").status_code == 204
    assert entry not in [e["id"] for e in history(team.admin, team.pagila)]


def test_a_query_is_saved_renamed_and_deleted(team: Team):
    path = f"/v1/connections/{team.pagila}/sql/saved"
    saved = save(team.admin, team.pagila, "  Late rentals ", "select * from")
    assert saved.status_code == 201, saved.text
    query = saved.json()
    assert (query["name"], query["sql"]) == ("Late rentals", "select * from")

    renamed = team.admin.patch(f"{path}/{query['id']}", json={"name": "late rentals"})

    assert renamed.status_code == 200, renamed.text
    assert [q["name"] for q in team.admin.get(path).json()] == ["late rentals"]
    assert team.admin.delete(f"{path}/{query['id']}").status_code == 204
    assert team.admin.get(path).json() == []
    assert team.admin.delete(f"{path}/{query['id']}").status_code == 404


def test_a_name_is_used_once_per_person(team: Team):
    path = f"/v1/connections/{team.pagila}/sql/saved"
    save(team.admin, team.pagila, "Revenue")
    other = save(team.admin, team.pagila, "Films").json()["id"]

    again = save(team.admin, team.pagila, "REVENUE")
    onto = team.admin.patch(f"{path}/{other}", json={"name": "revenue"})

    assert (again.status_code, onto.status_code) == (409, 409)
    assert error_of(again)["code"] == error_of(onto)["code"] == "already_exists"
    assert save(team.analyst, team.pagila, "Revenue").status_code == 201


def test_saved_queries_belong_to_one_person(services: Services, team: Team):
    path = f"/v1/connections/{team.pagila}/sql/saved"
    mine = save(team.admin, team.pagila, "Only mine").json()["id"]
    stranger = sign_in(services)

    for other in (team.analyst, stranger):
        assert other.patch(f"{path}/{mine}", json={"name": "taken"}).status_code == 404
        assert other.delete(f"{path}/{mine}").status_code == 404
    assert "Only mine" not in [q["name"] for q in team.analyst.get(path).json()]
    assert stranger.get(path).status_code == 404
    assert save(stranger, team.pagila, "x").status_code == 404
    assert team.admin.delete(f"{path}/not-an-id").status_code == 404
    assert "Only mine" in [q["name"] for q in team.admin.get(path).json()]


def test_saved_queries_have_a_limit(team: Team, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sql_library, "SAVED_LIMIT", 1)
    assert save(team.admin, team.sandbox, "one").status_code == 201

    full = save(team.admin, team.sandbox, "two")
    too_long = save(team.analyst, team.sandbox, "long", "x" * 20_481)

    assert (full.status_code, too_long.status_code) == (422, 422)
    assert "Delete one" in error_of(full)["details"]["hint"]


@pytest.mark.parametrize("table", ["sql_history", "saved_queries"])
def test_the_policy_hides_rows_from_other_people(engine: Engine, team: Team, table: str):
    run(team.admin, team.pagila, "select 1")
    save(team.admin, team.pagila, f"policy {table}")
    admin_id = team.admin.get("/v1/me").json()["user_id"]
    query = text(f"select count(*) from {table} where user_id = :admin")  # noqa: S608 - fixed names

    seen = []
    for person in (admin_id, team.analyst_id, None):
        with tenant_transaction(engine, team.tenant, person) as connection:
            seen.append(connection.execute(query, {"admin": admin_id}).scalar_one() > 0)

    assert seen == [True, False, False]


def test_leaving_the_workspace_or_removing_the_connection_deletes_them(
    engine: Engine, services: Services, platform_database: PlatformUrls
):
    admin, member = sign_in(services), sign_in(services)
    tenant = admin.get("/v1/me").json()["tenant_id"]
    member_id = join(engine, member, tenant)
    connection = admin.post(
        "/v1/connections", json={"name": "pagila", "read_dsn": pagila_dsn("read")}
    ).json()["id"]
    for client in (admin, member):
        assert save(client, connection, "kept").status_code == 201
    everyone = engine_for(platform_database.admin)

    def left() -> int:
        with everyone.connect() as found:
            return int(
                found.execute(
                    text("select count(*) from saved_queries where tenant_id = :t"), {"t": tenant}
                ).scalar_one()
            )

    assert left() == 2
    assert admin.delete(f"/v1/members/{member_id}").status_code == 204
    assert left() == 1
    assert admin.delete(f"/v1/connections/{connection}").status_code == 204
    assert left() == 0
    everyone.dispose()
