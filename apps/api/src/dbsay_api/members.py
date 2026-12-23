"""/v1/members and /v1/invites: who belongs to a workspace, with which role (LLD 15, ADR 0007).

An admin creates an invite for a role and passes its link on; whoever signs in and accepts it
joins with that role. The token is `<tenant_id>.<secret>` and is shown once; only a hash of the
secret is stored, so a copy of the database can't be used to join. An invite works once and for
seven days. A workspace always keeps one admin: the last one can't be demoted or removed.
"""

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from dbsay.errors import NotFound
from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Row, text

from dbsay_api.audit import record_audit
from dbsay_api.auth.accounts import membership
from dbsay_api.auth.dependencies import (
    CurrentPrincipal,
    Principal,
    engine_of,
    require_role,
    tenant_connection,
)
from dbsay_api.auth.routes import MembershipOut, start_session
from dbsay_api.errors import AlreadyExists, InvalidRequest
from dbsay_api.platform_db import tenant_transaction
from dbsay_api.services import Services, services

INVITE_LIFETIME = timedelta(days=7)
GONE = "this invite doesn't exist, was used already, or has expired"

Role = Literal["admin", "analyst"]
Found = Annotated[Services, Depends(services)]
Admin = Annotated[Principal, Depends(require_role("admin"))]
Tenant = Annotated[Connection, Depends(tenant_connection)]


class MemberOut(BaseModel):
    user_id: str
    name: str | None
    role: Role
    joined_at: datetime


class RoleChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Role


class InviteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Role = "analyst"


class InviteOut(BaseModel):
    id: str
    role: Role
    created_by: str
    created_at: datetime
    expires_at: datetime


class NewInvite(InviteOut):
    """`token` is shown only here. The dashboard puts it after `#` in the link, so it isn't sent
    to any server or written to an access log when the link is opened."""

    token: str


class Acceptance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=200)


def members_router() -> APIRouter:
    router = APIRouter(prefix="/v1/members", tags=["members"])

    @router.get("")
    def list_members(principal: Admin, connection: Tenant) -> list[MemberOut]:
        return members(connection)

    @router.patch("/{user_id}")
    def change_role(
        user_id: UUID, change: RoleChange, principal: Admin, connection: Tenant
    ) -> MemberOut:
        """Raises NotFound, and InvalidRequest for the workspace's last admin."""
        current = _locked_member(connection, str(user_id))
        if current.role == "admin" and change.role != "admin":
            _keep_an_admin(connection)
        connection.execute(
            text(
                "update memberships set role = :role"
                " where tenant_id = app_tenant() and user_id = :user"
            ),
            {"role": change.role, "user": str(user_id)},
        )
        details = {"user_id": str(user_id), "from": current.role, "to": change.role}
        record_audit(connection, principal, "member.role_changed", str(user_id), details)
        return current.model_copy(update={"role": change.role})

    @router.delete("/{user_id}", status_code=204)
    def remove(user_id: UUID, principal: Admin, connection: Tenant) -> None:
        """Their table grants go too. Raises NotFound, and InvalidRequest for the last admin."""
        current = _locked_member(connection, str(user_id))
        if current.role == "admin":
            _keep_an_admin(connection)
        parameters = {"user": str(user_id)}
        connection.execute(
            text(
                "delete from table_permissions where tenant_id = app_tenant() and user_id = :user"
            ),
            parameters,
        )
        connection.execute(
            text("delete from memberships where tenant_id = app_tenant() and user_id = :user"),
            parameters,
        )
        details = {"user_id": str(user_id), "role": current.role}
        record_audit(connection, principal, "member.removed", str(user_id), details)

    return router


def invites_router() -> APIRouter:
    router = APIRouter(prefix="/v1/invites", tags=["members"])

    @router.get("")
    def pending(principal: Admin, connection: Tenant, found: Found) -> list[InviteOut]:
        """Invites not accepted and not expired, newest first."""
        rows = connection.execute(
            text(
                "select id::text as id, role, created_by::text as created_by, created_at,"
                " expires_at from invites"
                " where accepted_at is null and expires_at > :now order by created_at desc"
            ),
            {"now": found.clock()},
        ).all()
        return [_invite_out(row) for row in rows]

    @router.post("", status_code=201)
    def create(new: InviteIn, principal: Admin, connection: Tenant, found: Found) -> NewInvite:
        secret = secrets.token_urlsafe(32)
        invite_id, now = str(uuid4()), found.clock()
        connection.execute(
            text(
                "insert into invites (id, tenant_id, secret_hash, role, created_by, created_at,"
                " expires_at) values (:id, :tenant, :hash, :role, :by, :now, :expires)"
            ),
            {
                "id": invite_id,
                "tenant": principal.tenant_id,
                "hash": _hash(secret),
                "role": new.role,
                "by": principal.user_id,
                "now": now,
                "expires": now + INVITE_LIFETIME,
            },
        )
        details = {"invite_id": invite_id, "role": new.role}
        record_audit(connection, principal, "member.invited", invite_id, details)
        return NewInvite(
            id=invite_id,
            role=new.role,
            created_by=principal.user_id,
            created_at=now,
            expires_at=now + INVITE_LIFETIME,
            token=f"{principal.tenant_id}.{secret}",
        )

    @router.delete("/{invite_id}", status_code=204)
    def withdraw(invite_id: UUID, principal: Admin, connection: Tenant) -> None:
        """Raises NotFound for an invite that was accepted or never existed."""
        removed = connection.execute(
            text("delete from invites where id = :id and accepted_at is null"),
            {"id": str(invite_id)},
        ).rowcount
        if not removed:
            raise NotFound("there is no open invite with that id")
        record_audit(connection, principal, "member.invite_withdrawn", str(invite_id), {})

    @router.post("/accept")
    def accept(
        acceptance: Acceptance, principal: CurrentPrincipal, found: Found, response: Response
    ) -> MembershipOut:
        """Join the invite's workspace and switch the session to it.

        Raises NotFound for a token that is wrong, used or expired (the same answer for each,
        so the reply says nothing about which), and AlreadyExists for a member.
        """
        tenant_id, secret = _split(acceptance.token)
        engine = engine_of(found)
        with tenant_transaction(engine, tenant_id, principal.user_id) as connection:
            role = _take_invite(connection, principal.user_id, secret, found.clock())
            joined = Principal(user_id=principal.user_id, tenant_id=tenant_id, role=role)
            details = {"role": role}
            record_audit(connection, joined, "member.joined", principal.user_id, details)
        member = membership(engine, principal.user_id, tenant_id)
        start_session(response, found, principal.user_id, member)
        return MembershipOut(
            tenant_id=member.tenant_id, tenant_name=member.tenant_name, role=member.role
        )

    return router


# Every query on memberships names the tenant: its policy also shows a person their own rows in
# other workspaces, so `where user_id = :user` alone could change or delete those.
MEMBER_COLUMNS = (
    "select m.user_id::text as user_id, coalesce(u.name, u.github_id) as name, m.role,"
    " m.created_at as joined_at"
)


def members(connection: Connection) -> list[MemberOut]:
    """Everyone in the caller's workspace, oldest first."""
    rows = connection.execute(
        text(
            f"{MEMBER_COLUMNS} from memberships m"
            " join users u on u.id = m.user_id where m.tenant_id = app_tenant()"
            " order by m.created_at, m.user_id"
        )
    ).all()
    return [_member_out(row) for row in rows]


def _locked_member(connection: Connection, user_id: str) -> MemberOut:
    # Lock every admin row first: two admins demoting each other at once would otherwise both
    # see the other one still there and leave the workspace with none.
    connection.execute(
        text(
            "select 1 from memberships where tenant_id = app_tenant() and role = 'admin' for update"
        )
    ).all()
    row = connection.execute(
        text(
            f"{MEMBER_COLUMNS} from memberships m"
            " join users u on u.id = m.user_id"
            " where m.tenant_id = app_tenant() and m.user_id = :user for update of m"
        ),
        {"user": user_id},
    ).one_or_none()
    if row is None:
        raise NotFound("that person isn't a member of this workspace")
    return _member_out(row)


def _keep_an_admin(connection: Connection) -> None:
    admins = connection.execute(
        text("select count(*) from memberships where tenant_id = app_tenant() and role = 'admin'")
    ).scalar_one()
    if admins <= 1:
        raise InvalidRequest(
            "a workspace needs at least one admin", hint="Make someone else an admin first."
        )


def _take_invite(connection: Connection, user_id: str, secret: str, now: datetime) -> Role:
    # Marking it used in the same statement that finds it means two people can't both take it.
    row = connection.execute(
        text(
            "update invites set accepted_by = :user, accepted_at = :now"
            " where secret_hash = :hash and accepted_at is null and expires_at > :now"
            " returning role"
        ),
        {"user": user_id, "now": now, "hash": _hash(secret)},
    ).one_or_none()
    if row is None:
        raise NotFound(GONE)
    already = connection.execute(
        text("select 1 from memberships where tenant_id = app_tenant() and user_id = :user"),
        {"user": user_id},
    ).first()
    if already is not None:
        # Raising rolls the transaction back, so the invite stays open for someone else.
        raise AlreadyExists("you are already a member of this workspace")
    connection.execute(
        text(
            "insert into memberships (tenant_id, user_id, role) values (app_tenant(), :user, :role)"
        ),
        {"user": user_id, "role": row.role},
    )
    role: Role = row.role
    return role


def _split(token: str) -> tuple[str, str]:
    tenant, _, secret = token.strip().partition(".")
    try:
        UUID(tenant)
    except ValueError as error:
        raise NotFound(GONE) from error
    if not secret:
        raise NotFound(GONE)
    return tenant, secret


def _hash(secret: str) -> bytes:
    # The secret is 256 random bits, so a fast hash is enough; there is nothing to guess.
    return hashlib.sha256(secret.encode()).digest()


def _member_out(row: Row[Any]) -> MemberOut:
    return MemberOut.model_validate(row._asdict())


def _invite_out(row: Row[Any]) -> InviteOut:
    return InviteOut.model_validate(row._asdict())
