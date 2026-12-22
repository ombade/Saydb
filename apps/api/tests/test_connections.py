"""/v1/connections, with the checks made by a real executor worker on the local Pagila."""

import os
from collections.abc import Iterator

import pytest
from celery.contrib.testing.worker import start_worker
from dbsay.security.crypto import LocalKeyProvider
from dbsay_api.app import create_app
from dbsay_api.databases import LocalOpener, RemoteOpener
from dbsay_api.migrate import upgrade
from dbsay_api.platform_db import engine_for, tenant_transaction
from dbsay_api.services import Services
from dbsay_api.settings import ApiSettings
from dbsay_api.worker.celery_app import DbSayCelery, WorkerContext, make_celery
from fastapi.testclient import TestClient
from platform_urls import PlatformUrls
from pydantic import SecretStr
from redis import Redis
from sqlalchemy import Engine, text
from worker_support import local_egress, pagila_dsn, redis_url

pytestmark = pytest.mark.integration

HEADERS = {"x-requested-with": "dbsay"}
KEYS = LocalKeyProvider(os.urandom(32))
_people = iter(range(9000, 10000))


@pytest.fixture(scope="module")
def engine(platform_database: PlatformUrls) -> Iterator[Engine]:
    upgrade(platform_database.owner)
    engine = engine_for(platform_database.app)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def celery() -> Iterator[DbSayCelery]:
    app = make_celery(redis_url())
    app.context = WorkerContext(redis=Redis.from_url(redis_url()), keys=KEYS, egress=local_egress())
    with start_worker(
        app, queues=["executor"], pool="threads", concurrency=2, perform_ping_check=False
    ):
        yield app


def api(engine: Engine, celery: DbSayCelery, **settings: object) -> TestClient:
    values: dict[str, object] = {"jwt_secret": SecretStr("s" * 40), "test_login": True, **settings}
    services = Services(
        settings=ApiSettings.model_validate(values),
        engine=engine,
        keys=KEYS,
        databases=RemoteOpener(celery, Redis.from_url(redis_url())),
    )
    client = TestClient(create_app(services=services), headers=HEADERS)
    person = next(_people)
    signed_in = client.post(
        "/v1/auth/test-login", json={"github_id": person, "login": f"p{person}"}
    )
    assert signed_in.status_code == 200, signed_in.text
    return client


def make_analyst(engine: Engine, client: TestClient) -> None:
    me = client.get("/v1/me").json()
    with tenant_transaction(engine, me["tenant_id"]) as connection:
        connection.execute(
            text("update memberships set role = 'analyst' where user_id = :user"),
            {"user": me["user_id"]},
        )


def create(client: TestClient, read_role: str = "read", **fields: object) -> dict[str, object]:
    body = {"name": "pagila", "read_dsn": pagila_dsn(read_role), **fields}  # type: ignore[arg-type]
    response = client.post("/v1/connections", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def test_an_admin_adds_a_connection_checked_by_the_executor(engine: Engine, celery: DbSayCelery):
    client = api(engine, celery)

    created = create(client)

    assert created["status"] == "ready"
    assert created["dialect"] == "postgres"
    assert created["writes_enabled"] is False
    assert created["privileges"] == {
        "user": "dbsay_read",
        "safe": True,
        "reasons": [],
        "fix_script": None,
    }
    assert created["warnings"] == []
    assert str(created["server_version"]).startswith("1")


def test_nothing_the_api_returns_holds_the_dsn(engine: Engine, celery: DbSayCelery):
    client = api(engine, celery)
    password = pagila_dsn("read").split(":")[2].split("@")[0]

    created = create(client)
    responses = [
        client.get("/v1/connections").text,
        client.get(f"/v1/connections/{created['id']}").text,
    ]

    assert password not in str(created)
    assert all(password not in body and "127.0.0.1" not in body for body in responses)


def test_a_dsn_pointing_at_the_cloud_metadata_address_is_blocked(
    engine: Engine, celery: DbSayCelery
):
    client = api(engine, celery)

    response = client.post(
        "/v1/connections",
        json={"name": "metadata", "read_dsn": pagila_dsn("read", host="169.254.169.254")},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "egress_blocked"
    assert client.get("/v1/connections").json() == []


def test_an_unknown_scheme_is_blocked_before_anything_is_sent(engine: Engine, celery: DbSayCelery):
    client = api(engine, celery)

    response = client.post(
        "/v1/connections", json={"name": "files", "read_dsn": "file:///etc/passwd"}
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "egress_blocked"


def test_a_read_credential_that_can_write_is_stored_with_a_warning(
    engine: Engine, celery: DbSayCelery
):
    client = api(engine, celery)

    created = create(client, read_role="write")

    assert created["status"] == "insecure"
    privileges = created["privileges"]
    assert isinstance(privileges, dict)
    assert privileges["safe"] is False
    assert "create role" in privileges["fix_script"].lower()
    assert created["warnings"]
    assert "dbsay_write can do more than read" in created["warnings"][0]  # type: ignore[index]


def test_the_api_can_be_set_to_refuse_such_a_credential(engine: Engine, celery: DbSayCelery):
    client = api(engine, celery, refuse_insecure_credentials=True)

    response = client.post(
        "/v1/connections", json={"name": "pagila", "read_dsn": pagila_dsn("write")}
    )

    error = response.json()["error"]
    assert response.status_code == 422
    assert error["code"] == "insecure_credentials"
    assert "create role" in error["details"]["hint"].lower()
    assert client.get("/v1/connections").json() == []


def test_the_check_reports_privileges_and_stores_nothing(engine: Engine, celery: DbSayCelery):
    client = api(engine, celery, refuse_insecure_credentials=True)

    safe = client.post("/v1/connections/check", json={"name": "p", "read_dsn": pagila_dsn("read")})
    unsafe = client.post(
        "/v1/connections/check", json={"name": "p", "read_dsn": pagila_dsn("write")}
    )

    assert safe.status_code == 200, safe.text
    assert safe.json()["dialect"] == "postgres"
    assert safe.json()["database"] == "pagila"
    assert safe.json()["privileges"]["safe"] is True
    assert safe.json()["refused"] is False
    assert unsafe.json()["privileges"]["safe"] is False
    assert "create role" in unsafe.json()["privileges"]["fix_script"].lower()
    assert unsafe.json()["refused"] is True
    assert "postgresql://" not in safe.text + unsafe.text
    assert client.get("/v1/connections").json() == []


def test_an_analyst_can_not_run_the_check(engine: Engine, celery: DbSayCelery):
    client = api(engine, celery)
    make_analyst(engine, client)

    response = client.post(
        "/v1/connections/check", json={"name": "p", "read_dsn": pagila_dsn("read")}
    )

    assert response.status_code == 403


def test_a_new_connection_has_no_job_yet(engine: Engine, celery: DbSayCelery):
    client = api(engine, celery)
    created = create(client)

    shown = client.get(f"/v1/connections/{created['id']}").json()

    assert shown["latest_job"] is None
    assert shown["active_version"] is None


def test_a_write_dsn_turns_writes_on(engine: Engine, celery: DbSayCelery):
    client = api(engine, celery)

    created = create(client, write_dsn=pagila_dsn("write"), write_policy="second_person")

    assert created["writes_enabled"] is True
    assert created["write_policy"] == "second_person"


def test_list_and_show_stay_inside_the_workspace(engine: Engine, celery: DbSayCelery):
    ana, ben = api(engine, celery), api(engine, celery)
    created = create(ana)

    assert [item["id"] for item in ana.get("/v1/connections").json()] == [created["id"]]
    assert ana.get(f"/v1/connections/{created['id']}").json()["active_version"] is None
    assert ben.get("/v1/connections").json() == []
    assert ben.get(f"/v1/connections/{created['id']}").status_code == 404
    assert ben.delete(f"/v1/connections/{created['id']}").status_code == 404


def test_a_bad_id_is_not_found(engine: Engine, celery: DbSayCelery):
    response = api(engine, celery).get("/v1/connections/not-a-uuid")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_an_analyst_reads_but_can_not_add_or_remove(engine: Engine, celery: DbSayCelery):
    client = api(engine, celery)
    created = create(client)
    make_analyst(engine, client)

    assert client.get("/v1/connections").status_code == 200
    added = client.post("/v1/connections", json={"name": "x", "read_dsn": pagila_dsn("read")})
    assert added.status_code == 403
    assert client.delete(f"/v1/connections/{created['id']}").status_code == 403


def test_deleting_removes_the_connection_and_its_stored_schema(engine: Engine, celery: DbSayCelery):
    client = api(engine, celery)
    created = create(client)
    tenant = client.get("/v1/me").json()["tenant_id"]
    with tenant_transaction(engine, tenant) as connection:
        connection.execute(
            text(
                "insert into schema_versions (id, tenant_id, connection_id, status)"
                " values ('v1', :tenant, :connection, 'active')"
            ),
            {"tenant": tenant, "connection": created["id"]},
        )

    response = client.delete(f"/v1/connections/{created['id']}")

    assert response.status_code == 204
    assert client.get(f"/v1/connections/{created['id']}").status_code == 404
    with tenant_transaction(engine, tenant) as connection:
        versions = connection.execute(text("select count(*) from schema_versions")).scalar_one()
        actions = connection.execute(
            text("select action from audit_log where subject = :id order by id"),
            {"id": created["id"]},
        ).scalars()
        assert versions == 0
        assert list(actions) == ["connection.created", "connection.deleted"]


def test_without_a_way_to_reach_databases_the_api_says_what_to_set(engine: Engine):
    services = Services(
        settings=ApiSettings(jwt_secret=SecretStr("s" * 40), test_login=True),
        engine=engine,
        keys=KEYS,
    )
    client = TestClient(create_app(services=services), headers=HEADERS)
    client.post("/v1/auth/test-login", json={"github_id": 8999, "login": "solo"})

    response = client.post("/v1/connections", json={"name": "p", "read_dsn": pagila_dsn("read")})

    assert response.status_code == 422
    assert "DBSAY_MASTER_KEY" in response.json()["error"]["details"]["hint"]


def test_without_a_queue_the_api_checks_the_database_itself(engine: Engine):
    services = Services(
        settings=ApiSettings(jwt_secret=SecretStr("s" * 40), test_login=True),
        engine=engine,
        keys=KEYS,
        databases=LocalOpener(KEYS, local_egress()),
    )
    client = TestClient(create_app(services=services), headers=HEADERS)
    client.post("/v1/auth/test-login", json={"github_id": 8998, "login": "single"})

    assert create(client)["status"] == "ready"
    blocked = client.post(
        "/v1/connections",
        json={"name": "m", "read_dsn": pagila_dsn("read", host="169.254.169.254")},
    )
    assert blocked.json()["error"]["code"] == "egress_blocked"
