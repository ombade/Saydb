"""Sign-in through GitHub (faked), sessions, roles and the CSRF header (ADR 0005)."""

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Annotated
from urllib.parse import parse_qs, urlparse

import pytest
from dbsay.security.crypto import LocalKeyProvider
from dbsay_api.app import create_app
from dbsay_api.auth.dependencies import Principal, require_role
from dbsay_api.auth.github import GitHubUser
from dbsay_api.auth.tokens import Claims, issue
from dbsay_api.migrate import upgrade
from dbsay_api.platform_db import engine_for, tenant_transaction
from dbsay_api.services import Services
from dbsay_api.settings import ApiSettings
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from platform_urls import PlatformUrls
from pydantic import SecretStr
from sqlalchemy import Engine, text

pytestmark = pytest.mark.integration

SECRET = "j" * 40
HEADERS = {"x-requested-with": "dbsay"}


class FakeGitHub:
    def __init__(self) -> None:
        self.people: dict[str, GitHubUser] = {}

    def authorize_url(self, state: str) -> str:
        return f"https://github.example/authorize?state={state}"

    def exchange(self, code: str) -> GitHubUser:
        return self.people[code]


@pytest.fixture(scope="module")
def engine(platform_database: PlatformUrls) -> Iterator[Engine]:
    upgrade(platform_database.owner)
    engine = engine_for(platform_database.app)
    yield engine
    engine.dispose()


@pytest.fixture
def github() -> FakeGitHub:
    return FakeGitHub()


def build(engine: Engine, github: FakeGitHub, **settings: object) -> FastAPI:
    values: dict[str, object] = {"jwt_secret": SecretStr(SECRET), **settings}
    services = Services(
        settings=ApiSettings.model_validate(values),
        engine=engine,
        github=github,
        keys=LocalKeyProvider(os.urandom(32)),
    )
    app = create_app(services=services)

    @app.get("/v1/admin-only")
    def admin_only(
        principal: Annotated[Principal, Depends(require_role("admin"))],
    ) -> dict[str, str]:
        return {"user": principal.user_id}

    @app.post("/v1/change")
    def change() -> dict[str, str]:
        return {"changed": "yes"}

    return app


def sign_in(client: TestClient, github: FakeGitHub, github_id: int, login: str) -> None:
    code = f"code-{github_id}"
    github.people[code] = GitHubUser(id=github_id, login=login)
    start = client.get("/v1/auth/github/start", follow_redirects=False)
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    done = client.get(f"/v1/auth/github/callback?code={code}&state={state}", follow_redirects=False)
    assert done.status_code == 302, done.text


def test_first_sign_in_creates_a_workspace_and_a_session(engine: Engine, github: FakeGitHub):
    client = TestClient(build(engine, github))

    sign_in(client, github, 501, "ana")
    me = client.get("/v1/me").json()

    assert me["role"] == "admin"
    assert [m["tenant_name"] for m in me["memberships"]] == ["ana's workspace"]


def test_signing_in_again_keeps_the_same_workspace(engine: Engine, github: FakeGitHub):
    first, second = TestClient(build(engine, github)), TestClient(build(engine, github))

    sign_in(first, github, 502, "ben")
    sign_in(second, github, 502, "ben")

    assert first.get("/v1/me").json()["tenant_id"] == second.get("/v1/me").json()["tenant_id"]


def test_the_session_cookie_is_out_of_reach_of_scripts(engine: Engine, github: FakeGitHub):
    client = TestClient(
        build(engine, github, environment="production"), base_url="https://testserver"
    )
    github.people["c"] = GitHubUser(id=503, login="cy")
    start = client.get("/v1/auth/github/start", follow_redirects=False)
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]

    done = client.get(f"/v1/auth/github/callback?code=c&state={state}", follow_redirects=False)
    assert done.status_code == 302, done.text

    cookie = next(
        v for k, v in done.headers.multi_items() if k == "set-cookie" and "dbsay_session" in v
    )
    assert "HttpOnly" in cookie
    assert "SameSite=lax" in cookie
    assert "Secure" in cookie


def test_a_callback_with_the_wrong_state_is_refused(engine: Engine, github: FakeGitHub):
    client = TestClient(build(engine, github))
    github.people["c"] = GitHubUser(id=504, login="di")
    client.get("/v1/auth/github/start", follow_redirects=False)

    response = client.get("/v1/auth/github/callback?code=c&state=forged", follow_redirects=False)

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "sign_in_failed"
    assert "dbsay_session" not in response.headers.get("set-cookie", "")


def test_a_callback_without_a_started_sign_in_is_refused(engine: Engine, github: FakeGitHub):
    github.people["c"] = GitHubUser(id=505, login="ed")

    response = TestClient(build(engine, github)).get(
        "/v1/auth/github/callback?code=c&state=anything", follow_redirects=False
    )

    assert response.status_code == 400


def test_no_session_means_unauthenticated(engine: Engine, github: FakeGitHub):
    response = TestClient(build(engine, github)).get("/v1/me")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"


def test_an_expired_session_is_refused(engine: Engine, github: FakeGitHub):
    client = TestClient(build(engine, github))
    sign_in(client, github, 506, "fa")
    me = client.get("/v1/me").json()
    old = issue(
        Claims(sub=me["user_id"], tenant_id=me["tenant_id"], role="admin"),
        SECRET,
        datetime.now(UTC) - timedelta(hours=2),
        timedelta(hours=1),
    )

    response = TestClient(build(engine, github)).get(
        "/v1/me", headers={"authorization": f"Bearer {old}"}
    )

    assert response.status_code == 401


def test_a_session_signed_with_another_secret_is_refused(engine: Engine, github: FakeGitHub):
    forged = issue(
        Claims(sub="someone", tenant_id="anywhere", role="admin"),
        "f" * 40,
        datetime.now(UTC),
        timedelta(hours=1),
    )

    response = TestClient(build(engine, github)).get(
        "/v1/me", headers={"authorization": f"Bearer {forged}"}
    )

    assert response.status_code == 401


def test_an_analyst_can_not_call_an_admin_endpoint(engine: Engine, github: FakeGitHub):
    client = TestClient(build(engine, github))
    sign_in(client, github, 507, "gus")
    me = client.get("/v1/me").json()
    with tenant_transaction(engine, me["tenant_id"]) as connection:
        connection.execute(
            text("update memberships set role = 'analyst' where user_id = :u"), {"u": me["user_id"]}
        )

    response = client.get("/v1/admin-only")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "permission_denied"


def test_an_admin_can_call_an_admin_endpoint(engine: Engine, github: FakeGitHub):
    client = TestClient(build(engine, github))
    sign_in(client, github, 508, "hal")

    assert client.get("/v1/admin-only").status_code == 200


def test_a_removed_member_loses_access_at_once(engine: Engine, github: FakeGitHub):
    client = TestClient(build(engine, github))
    sign_in(client, github, 509, "ida")
    me = client.get("/v1/me").json()
    with tenant_transaction(engine, me["tenant_id"]) as connection:
        connection.execute(text("delete from memberships where user_id = :u"), {"u": me["user_id"]})

    assert client.get("/v1/me").status_code == 401


def test_a_change_without_the_header_is_refused(engine: Engine, github: FakeGitHub):
    client = TestClient(build(engine, github))

    without = client.post("/v1/change")
    with_header = client.post("/v1/change", headers=HEADERS)

    assert without.status_code == 403
    assert with_header.status_code == 200


def test_switching_to_a_workspace_you_are_not_in_is_refused(engine: Engine, github: FakeGitHub):
    ours, theirs = TestClient(build(engine, github)), TestClient(build(engine, github))
    sign_in(ours, github, 510, "jo")
    sign_in(theirs, github, 511, "kim")
    their_tenant = theirs.get("/v1/me").json()["tenant_id"]

    response = ours.post("/v1/auth/tenant", json={"tenant_id": their_tenant}, headers=HEADERS)

    assert response.status_code == 404
    assert ours.get("/v1/me").json()["tenant_id"] != their_tenant


def test_logging_out_ends_the_session(engine: Engine, github: FakeGitHub):
    client = TestClient(build(engine, github))
    sign_in(client, github, 512, "lu")

    client.post("/v1/auth/logout", headers=HEADERS)

    assert client.get("/v1/me").status_code == 401


def test_test_login_is_off_unless_turned_on(engine: Engine, github: FakeGitHub):
    response = TestClient(build(engine, github)).post(
        "/v1/auth/test-login", json={"github_id": 513, "login": "mo"}, headers=HEADERS
    )

    assert response.status_code == 404


def test_test_login_signs_in_when_turned_on(engine: Engine, github: FakeGitHub):
    # Outside development the cookie is Secure, so the client has to use https to get it back.
    app = build(engine, github, test_login=True, environment="test")
    client = TestClient(app, base_url="https://testserver")

    client.post("/v1/auth/test-login", json={"github_id": 514, "login": "ned"}, headers=HEADERS)

    assert client.get("/v1/me").json()["role"] == "admin"


def test_test_login_can_not_be_turned_on_in_production():
    with pytest.raises(ValueError, match="test_login"):
        ApiSettings(environment="production", test_login=True)
