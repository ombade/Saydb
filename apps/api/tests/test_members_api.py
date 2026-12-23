"""Members and invites: joining a workspace, changing roles, and keeping one admin (ADR 0007)."""

import dataclasses
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from dbsay.security.crypto import LocalKeyProvider
from dbsay_api.app import create_app
from dbsay_api.migrate import upgrade
from dbsay_api.platform_db import engine_for, tenant_transaction
from dbsay_api.services import Services
from dbsay_api.settings import ApiSettings
from fastapi.testclient import TestClient
from platform_urls import PlatformUrls
from pydantic import SecretStr
from sqlalchemy import Engine, text

pytestmark = pytest.mark.integration

HEADERS = {"x-requested-with": "dbsay"}
_people = iter(range(27000, 28000))


class Clock:
    def __init__(self) -> None:
        self.now = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture(scope="module")
def engine(platform_database: PlatformUrls) -> Iterator[Engine]:
    upgrade(platform_database.owner)
    engine = engine_for(platform_database.app)
    yield engine
    engine.dispose()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def services(engine: Engine, clock: Clock) -> Services:
    return Services(
        settings=ApiSettings(jwt_secret=SecretStr("m" * 40), test_login=True),
        engine=engine,
        keys=LocalKeyProvider(os.urandom(32)),
        clock=clock,
    )


@dataclasses.dataclass
class Person:
    client: TestClient
    user_id: str
    tenant_id: str
    github_id: int

    def sign_in_again(self) -> None:
        login = {"github_id": self.github_id, "login": f"m{self.github_id}"}
        assert self.client.post("/v1/auth/test-login", json=login).status_code == 200


def sign_in(services: Services) -> Person:
    client = TestClient(create_app(services=services), headers=HEADERS)
    number = next(_people)
    signed = client.post("/v1/auth/test-login", json={"github_id": number, "login": f"m{number}"})
    assert signed.status_code == 200, signed.text
    me = client.get("/v1/me").json()
    return Person(client, me["user_id"], me["tenant_id"], number)


def invite(admin: Person, role: str = "analyst") -> str:
    created = admin.client.post("/v1/invites", json={"role": role})
    assert created.status_code == 201, created.text
    token: str = created.json()["token"]
    return token


def join(admin: Person, person: Person, role: str = "analyst") -> None:
    accepted = person.client.post("/v1/invites/accept", json={"token": invite(admin, role)})
    assert accepted.status_code == 200, accepted.text


def test_an_invite_adds_the_person_with_its_role_and_switches_their_session(services: Services):
    admin, ben = sign_in(services), sign_in(services)

    accepted = ben.client.post("/v1/invites/accept", json={"token": invite(admin, "admin")})

    assert accepted.json()["tenant_id"] == admin.tenant_id
    me = ben.client.get("/v1/me").json()
    assert (me["tenant_id"], me["role"]) == (admin.tenant_id, "admin")
    listed = admin.client.get("/v1/members").json()
    assert [(m["user_id"], m["role"]) for m in listed] == [
        (admin.user_id, "admin"),
        (ben.user_id, "admin"),
    ]


def test_an_invite_works_once(services: Services):
    admin, ben, cleo = sign_in(services), sign_in(services), sign_in(services)
    token = invite(admin)
    ben.client.post("/v1/invites/accept", json={"token": token})

    again = cleo.client.post("/v1/invites/accept", json={"token": token})

    assert again.status_code == 404
    assert cleo.client.get("/v1/me").json()["tenant_id"] == cleo.tenant_id


def test_an_invite_expires_after_seven_days(services: Services, clock: Clock):
    admin, ben = sign_in(services), sign_in(services)
    token = invite(admin)
    clock.now += timedelta(days=7, seconds=1)
    # Their sessions expired with the clock too.
    admin.sign_in_again()
    ben.sign_in_again()

    late = ben.client.post("/v1/invites/accept", json={"token": token})

    assert late.status_code == 404
    assert admin.client.get("/v1/invites").json() == []


def test_a_wrong_or_malformed_token_gets_the_same_answer(services: Services):
    admin, ben = sign_in(services), sign_in(services)
    real = invite(admin)
    tenant, _, secret = real.partition(".")

    answers = [
        ben.client.post("/v1/invites/accept", json={"token": token}).json()["error"]
        for token in (f"{tenant}.{secret[::-1]}", f"{ben.tenant_id}.{secret}", "nonsense", tenant)
    ]

    assert {(answer["code"], answer["message"]) for answer in answers} == {
        ("not_found", "this invite doesn't exist, was used already, or has expired")
    }


def test_a_member_can_not_join_twice(services: Services):
    admin, ben = sign_in(services), sign_in(services)
    join(admin, ben)

    token = invite(admin)

    again = ben.client.post("/v1/invites/accept", json={"token": token})

    assert again.status_code == 409
    assert len(admin.client.get("/v1/invites").json()) == 1, "the invite stays open"


def test_only_admins_manage_members_and_invites(services: Services):
    admin, ben = sign_in(services), sign_in(services)
    join(admin, ben, "analyst")

    refused = [
        ben.client.get("/v1/members").status_code,
        ben.client.post("/v1/invites", json={"role": "admin"}).status_code,
        ben.client.get("/v1/invites").status_code,
        ben.client.patch(f"/v1/members/{admin.user_id}", json={"role": "analyst"}).status_code,
        ben.client.delete(f"/v1/members/{admin.user_id}").status_code,
    ]

    assert refused == [403] * 5


def test_the_last_admin_can_not_be_demoted_or_removed(services: Services):
    admin, ben = sign_in(services), sign_in(services)
    join(admin, ben, "analyst")

    demoted = admin.client.patch(f"/v1/members/{admin.user_id}", json={"role": "analyst"})
    removed = admin.client.delete(f"/v1/members/{admin.user_id}")

    assert (demoted.status_code, removed.status_code) == (422, 422)
    assert "at least one admin" in demoted.json()["error"]["message"]

    promoted = admin.client.patch(f"/v1/members/{ben.user_id}", json={"role": "admin"})
    assert promoted.json()["role"] == "admin"
    assert (
        admin.client.patch(f"/v1/members/{admin.user_id}", json={"role": "analyst"}).status_code
        == 200
    )


def test_a_removed_member_loses_access_at_once(services: Services):
    admin, ben = sign_in(services), sign_in(services)
    join(admin, ben)

    removed = admin.client.delete(f"/v1/members/{ben.user_id}")

    assert removed.status_code == 204
    assert ben.client.get("/v1/connections").status_code == 401
    assert [m["user_id"] for m in admin.client.get("/v1/members").json()] == [admin.user_id]


def test_changes_in_one_workspace_leave_the_persons_other_workspaces_alone(
    services: Services, engine: Engine
):
    admin, ben = sign_in(services), sign_in(services)
    join(admin, ben, "admin")
    # Ben is now admin of his own workspace and of admin's; admin demotes and removes him there.
    admin.client.patch(f"/v1/members/{ben.user_id}", json={"role": "analyst"})
    admin.client.delete(f"/v1/members/{ben.user_id}")

    with tenant_transaction(engine, ben.tenant_id, ben.user_id) as connection:
        own = connection.execute(
            text("select role from memberships where tenant_id = :t and user_id = :u"),
            {"t": ben.tenant_id, "u": ben.user_id},
        ).scalar_one()
    assert own == "admin"


def test_pending_invites_can_be_listed_and_withdrawn(services: Services):
    admin, ben = sign_in(services), sign_in(services)
    token = invite(admin, "admin")
    [pending] = admin.client.get("/v1/invites").json()
    assert pending["role"] == "admin"
    assert "token" not in pending

    withdrawn = admin.client.delete(f"/v1/invites/{pending['id']}")
    accepted = ben.client.post("/v1/invites/accept", json={"token": token})

    assert (withdrawn.status_code, accepted.status_code) == (204, 404)
    assert admin.client.get("/v1/invites").json() == []


def test_member_changes_are_audited(services: Services):
    admin, ben = sign_in(services), sign_in(services)
    join(admin, ben, "analyst")
    admin.client.patch(f"/v1/members/{ben.user_id}", json={"role": "admin"})
    admin.client.delete(f"/v1/members/{ben.user_id}")

    events = admin.client.get("/v1/audit", params={"limit": 50}).json()

    actions = [event["action"] for event in events if event["action"].startswith("member.")]
    assert actions == ["member.removed", "member.role_changed", "member.joined", "member.invited"]
    joined = next(event for event in events if event["action"] == "member.joined")
    assert joined["actor"] == ben.user_id


def test_only_a_hash_of_the_invite_secret_is_stored(services: Services, engine: Engine):
    admin = sign_in(services)
    token = invite(admin)
    secret = token.partition(".")[2]

    with tenant_transaction(engine, admin.tenant_id) as connection:
        stored = connection.execute(text("select secret_hash from invites")).scalars().all()

    assert all(secret.encode() not in bytes(value) for value in stored)
    assert len(stored) == 1
