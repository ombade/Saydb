"""Rows for the audit log. The table is insert-only for the app role (migration 0001)."""

import json
from typing import Any

from sqlalchemy import Connection, text

from dbsay_api.auth.dependencies import Principal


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
