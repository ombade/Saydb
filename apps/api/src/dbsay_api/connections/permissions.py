"""Which tables each member may see on a connection (PRD section 5, LLD 15).

Admins see every table. An analyst sees the tables an admin lists for them, and nothing before
that. What they may not see stays out of retrieval, schema lookups, glossary hints and the guard's
context: questions pass these tables to the SDK as `allowed_tables`.
"""

import json

from dbsay.errors import NotFound
from dbsay.ingestion.pipeline import ready_version
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine, text

from dbsay_api.auth.dependencies import Principal
from dbsay_api.connections.records import get_connection
from dbsay_api.errors import InvalidRequest
from dbsay_api.platform_db import tenant_transaction
from dbsay_api.store import PostgresStateStore

MAX_TABLES = 5_000


class MemberTables(BaseModel):
    """`tables` is None for an admin, who sees every table."""

    user_id: str
    name: str | None
    role: str
    tables: list[str] | None


class PermissionsOut(BaseModel):
    members: list[MemberTables]


class Grant(BaseModel):
    """Replace one analyst's tables, as `schema.name`. An empty list hides every table."""

    model_config = ConfigDict(extra="forbid")

    user_id: str
    tables: list[str] = Field(max_length=MAX_TABLES)


def list_permissions(connection: Connection, connection_id: str) -> PermissionsOut:
    found = get_connection(connection, connection_id).id
    members = connection.execute(
        text(
            "select m.user_id::text as user_id, coalesce(u.name, u.github_id) as name, m.role"
            " from memberships m join users u on u.id = m.user_id"
            " where m.tenant_id = app_tenant() order by m.created_at, m.user_id"
        )
    ).all()
    grants: dict[str, list[str]] = {}
    for row in connection.execute(
        text(
            "select user_id::text as user_id, table_ref from table_permissions"
            " where connection_id = cast(:connection as uuid) order by table_ref"
        ),
        {"connection": found},
    ):
        grants.setdefault(row.user_id, []).append(row.table_ref)
    return PermissionsOut(
        members=[
            MemberTables(
                user_id=member.user_id,
                name=member.name,
                role=member.role,
                tables=None if member.role == "admin" else grants.get(member.user_id, []),
            )
            for member in members
        ]
    )


def set_permissions(
    engine: Engine, principal: Principal, connection_id: str, grant: Grant
) -> MemberTables:
    """Replace a member's tables. Every table must be in the connection's current schema.

    Raises NotFound for an unknown connection or someone outside the workspace, InvalidRequest
    for a table the schema doesn't have, and IngestionIncomplete before the schema is read.
    """
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        found = get_connection(connection, connection_id).id
    store = PostgresStateStore(engine, principal.tenant_id)
    known = {str(table.ref) for table in store.tables(ready_version(store, found))}
    unknown = sorted(set(grant.tables) - known)
    if unknown:
        raise InvalidRequest(f"the schema has no table {unknown[0]}")
    tables = sorted(set(grant.tables))
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        member = _member(connection, grant.user_id)
        connection.execute(
            text(
                "delete from table_permissions where connection_id = cast(:connection as uuid)"
                " and user_id = cast(:user as uuid)"
            ),
            {"connection": found, "user": member.user_id},
        )
        if tables:
            connection.execute(
                text(
                    "insert into table_permissions (tenant_id, connection_id, user_id, table_ref)"
                    " values (:tenant, :connection, :user, :table)"
                ),
                [
                    {
                        "tenant": principal.tenant_id,
                        "connection": found,
                        "user": member.user_id,
                        "table": table,
                    }
                    for table in tables
                ],
            )
        connection.execute(
            text(
                "insert into audit_log (tenant_id, actor, action, subject, details)"
                " values (:tenant, :actor, 'permissions.changed', :subject,"
                " cast(:details as jsonb))"
            ),
            {
                "tenant": principal.tenant_id,
                "actor": principal.user_id,
                "subject": found,
                "details": json.dumps({"user_id": member.user_id, "tables": tables}),
            },
        )
    return member.model_copy(update={"tables": None if member.role == "admin" else tables})


def _member(connection: Connection, user_id: str) -> MemberTables:
    row = connection.execute(
        text(
            "select m.user_id::text as user_id, coalesce(u.name, u.github_id) as name, m.role"
            " from memberships m join users u on u.id = m.user_id"
            " where m.tenant_id = app_tenant() and m.user_id::text = :user"
        ),
        {"user": user_id},
    ).one_or_none()
    if row is None:
        raise NotFound("that person isn't a member of this workspace")
    return MemberTables(user_id=row.user_id, name=row.name, role=row.role, tables=None)
