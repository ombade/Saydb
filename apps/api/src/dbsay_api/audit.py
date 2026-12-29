"""The audit log: one row per sensitive action, and /v1/audit to read it (LLD 15).

The app role may only insert and select (migration 0001), so a row can't be changed later.
Actions: `connection.created`, `connection.deleted`, `ingestion.started`, `permissions.changed`,
`schema.table_edited`, `schema.relationship_decided`, `glossary.term_saved`,
`glossary.term_removed`, `verified_query.saved`, `verified_query.removed`, `sql.run`,
`dashboard.run`, `dashboard.shared`, `dashboard.unshared`, `dashboard.deleted`, the `member.*`
actions (`members.py`), and the write states.
"""

import json
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import Connection, text

from dbsay_api.auth.dependencies import Principal, require_role, tenant_connection


def record_audit(
    connection: Connection,
    principal: Principal,
    action: str,
    subject: str,
    details: dict[str, Any],
) -> None:
    """Add one row in the caller's transaction, so the change and its record commit together."""
    connection.execute(
        text(
            "insert into audit_log (tenant_id, actor, action, subject, details)"
            " values (:tenant, :actor, :action, :subject, cast(:details as jsonb))"
        ),
        {
            "tenant": principal.tenant_id,
            "actor": principal.user_id,
            "action": action,
            "subject": subject,
            "details": json.dumps(details),
        },
    )


class AuditEvent(BaseModel):
    """`subject` is the connection id, or the write request id for write events, whose `action`
    is the state the request moved to (`previewed`, `approved`, `executed`, ...)."""

    id: int
    at: datetime
    actor: str
    action: str
    subject: str | None
    details: dict[str, Any]


def audit_router() -> APIRouter:
    router = APIRouter(prefix="/v1/audit", tags=["audit"])

    @router.get("")
    def list_events(
        principal: Annotated[Principal, Depends(require_role("admin"))],
        connection: Annotated[Connection, Depends(tenant_connection)],
        action: Annotated[str | None, Query(max_length=64)] = None,
        subject: Annotated[str | None, Query(max_length=64)] = None,
        actor: Annotated[str | None, Query(max_length=64, description="a user id")] = None,
        before: Annotated[
            int | None, Query(ge=1, description="an event id, for the next page")
        ] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> list[AuditEvent]:
        """Newest first. Pass the last id of a page as `before` for the next one."""
        return audit_events(connection, action, subject, actor, before, limit)

    return router


def audit_events(
    connection: Connection,
    action: str | None,
    subject: str | None,
    actor: str | None,
    before: int | None,
    limit: int,
) -> list[AuditEvent]:
    rows = connection.execute(
        text(
            "select id, at, actor, action, subject, details from audit_log"
            " where (cast(:action as text) is null or action = :action)"
            " and (cast(:subject as text) is null or subject = :subject)"
            " and (cast(:actor as text) is null or actor = :actor)"
            " and (cast(:before as bigint) is null or id < :before)"
            " order by id desc limit :limit"
        ),
        {
            "action": action,
            "subject": subject,
            "actor": actor,
            "before": before,
            "limit": limit,
        },
    ).all()
    return [AuditEvent.model_validate(row._asdict()) for row in rows]
