"""/v1/traces: what happened while a question was answered (LLD 15, 17).

A trace holds stage names, prompt versions, token counts and SQL, never result rows; errors in it
were scrubbed when it was saved. An admin sees every trace in the workspace; anyone else sees
only the traces of their own questions. Someone else's trace is a 404, not a 403, so ids can't be
probed.
"""

from datetime import datetime
from typing import Annotated

from dbsay.errors import NotFound
from dbsay.observability.trace import Trace
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import Connection, text

from dbsay_api.auth.dependencies import CurrentPrincipal, Principal, engine_of, tenant_connection
from dbsay_api.connections.records import get_connection
from dbsay_api.services import Services, services
from dbsay_api.store import PostgresStateStore

TenantConnection = Annotated[Connection, Depends(tenant_connection)]


class TraceSummary(BaseModel):
    id: str
    created_at: datetime
    caller: str
    question: str
    outcome: str
    feedback: bool | None


def traces_router() -> APIRouter:
    router = APIRouter(prefix="/v1/traces", tags=["traces"])

    @router.get("")
    def list_all(
        principal: CurrentPrincipal,
        connection: TenantConnection,
        connection_id: str,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> list[TraceSummary]:
        """The latest traces on a connection, newest first; a member's own only."""
        found = get_connection(connection, connection_id).id
        return latest_traces(connection, principal, found, limit)

    @router.get("/{trace_id}")
    def show(
        trace_id: str,
        principal: CurrentPrincipal,
        found: Annotated[Services, Depends(services)],
    ) -> Trace:
        trace = PostgresStateStore(engine_of(found), principal.tenant_id).trace(trace_id)
        if trace is None or not may_see(principal, trace):
            raise NotFound(f"there is no trace {trace_id}")
        return trace

    return router


def may_see(principal: Principal, trace: Trace) -> bool:
    return principal.role == "admin" or trace.caller == principal.user_id


def latest_traces(
    connection: Connection, principal: Principal, connection_id: str, limit: int
) -> list[TraceSummary]:
    query = "select record::text as record from traces where connection_id = :connection"
    values: dict[str, object] = {"connection": connection_id, "limit": limit}
    if principal.role != "admin":
        query += " and record->>'caller' = :caller"
        values["caller"] = principal.user_id
    query += " order by created_at desc, id desc limit :limit"
    rows = connection.execute(text(query), values).scalars()
    traces = [Trace.model_validate_json(row) for row in rows]
    return [
        TraceSummary(
            id=trace.id,
            created_at=trace.created_at,
            caller=trace.caller,
            question=trace.question,
            outcome=trace.outcome,
            feedback=trace.feedback,
        )
        for trace in traces
    ]
