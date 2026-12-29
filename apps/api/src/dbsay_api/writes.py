"""/v1/writes: approving, rejecting and running the changes questions propose (LLD 11, 15).

The SDK's WriteFlow does the work: a request runs at most once, the approval is for one exact
statement (its hash), and execution checks the schema and permissions again. This module adds
who may do what:

- approve: under `self_confirmation` the requester or an admin; under `second_person` anyone in
  the workspace except the requester;
- reject: the requester or an admin;
- execute: the requester or the approver, with an `Idempotency-Key` header. A repeat returns the
  first result and runs nothing.

Everyone must be able to see every table the statement touches. An analyst doesn't see requests
on tables hidden from them, even in the list, because the preview holds rows of those tables.
"""

import json
from dataclasses import replace
from datetime import datetime
from typing import Annotated, Any, cast

import sqlglot
from dbsay.adapters.base import ConnectionInfo
from dbsay.config import ExecutionConfig
from dbsay.errors import ConfigError, NotFound, PermissionDenied
from dbsay.guard import GuardContext
from dbsay.ingestion.pipeline import ready_version
from dbsay.models import TableRef
from dbsay.pipeline.orchestrator import Catalog
from dbsay.writes.flow import WriteFlow
from dbsay.writes.models import WriteLimits, WriteRequest, WriteState
from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine, text
from sqlglot import exp

from dbsay_api.auth.dependencies import CurrentPrincipal, Principal, engine_of
from dbsay_api.connections.ask import stored_info
from dbsay_api.connections.schema import visible_tables
from dbsay_api.credentials import load_sealed_connection
from dbsay_api.platform_db import tenant_transaction
from dbsay_api.services import Services, services
from dbsay_api.store import PostgresStateStore
from dbsay_api.worker.wire import plain

Found = Annotated[Services, Depends(services)]
LIST_LIMIT = 100


class PreviewOut(BaseModel):
    affected_rows: int
    sample_rows: list[dict[str, Any]]
    cascades: list[str]
    triggers: list[str]


class WriteOut(BaseModel):
    id: str
    connection_id: str
    state: str
    sql: str
    sql_hash: str
    preview: PreviewOut
    requested_by: str
    approved_by: str | None
    approval_kind: str | None
    write_policy: str
    expires_at: datetime
    outcome: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


class Approval(BaseModel):
    """The hash the approver was shown, so the approval is for that statement only."""

    model_config = ConfigDict(extra="forbid")

    sql_hash: str = Field(min_length=1, max_length=128)


class _Context(BaseModel):
    """Everything about a request and its connection that a decision needs."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    request: WriteRequest
    policy: str
    info: ConnectionInfo
    visible: frozenset[str] | None


def writes_router() -> APIRouter:
    router = APIRouter(prefix="/v1/writes", tags=["writes"])

    @router.get("")
    def list_all(
        principal: CurrentPrincipal, found: Found, state: WriteState | None = None
    ) -> list[WriteOut]:
        """The newest 100 requests the caller may see, optionally in one state."""
        engine = engine_of(found)
        store = PostgresStateStore(engine, principal.tenant_id)
        with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
            ids = _request_ids(connection, state)
        shown = []
        for request_id in ids:
            context = _load(engine, store, principal, request_id)
            if _may_see(principal, context):
                shown.append(_out(context))
        return shown

    @router.get("/{request_id}")
    def show(request_id: str, principal: CurrentPrincipal, found: Found) -> WriteOut:
        return _out(_visible(engine_of(found), principal, request_id))

    @router.post("/{request_id}/approve")
    def approve(
        request_id: str, approval: Approval, principal: CurrentPrincipal, found: Found
    ) -> WriteOut:
        engine = engine_of(found)
        context = _visible(engine, principal, request_id)
        _check_approver(principal, context)
        approved = _flow(found, principal, context).approve(
            request_id, principal.user_id, approval.sql_hash
        )
        return _out(context.model_copy(update={"request": approved}))

    @router.post("/{request_id}/reject")
    def reject(request_id: str, principal: CurrentPrincipal, found: Found) -> WriteOut:
        context = _visible(engine_of(found), principal, request_id)
        if principal.role != "admin" and principal.user_id != context.request.requested_by:
            raise PermissionDenied("only the requester or an admin can reject a write")
        rejected = _flow(found, principal, context).reject(request_id, principal.user_id)
        return _out(context.model_copy(update={"request": rejected}))

    @router.post("/{request_id}/execute")
    def execute(
        request_id: str,
        principal: CurrentPrincipal,
        found: Found,
        idempotency_key: Annotated[str, Header(min_length=8, max_length=128)],
    ) -> WriteOut:
        """Run an approved write once. The header makes a retry after a lost response safe to
        send; the request itself never runs twice, whatever key a repeat carries."""
        context = _visible(engine_of(found), principal, request_id)
        request = context.request
        if principal.user_id not in {request.requested_by, request.approved_by}:
            raise PermissionDenied("only the requester or the approver can run a write")
        guard = _guard_context(found, principal, context)
        done = _flow(found, principal, context).execute(request_id, guard, principal.user_id)
        return _out(context.model_copy(update={"request": done}))

    return router


def write_limits(execution: ExecutionConfig) -> WriteLimits:
    """The limits DbSay proposes writes with, so the approval window is the same."""
    return WriteLimits(
        statement_timeout_ms=execution.statement_timeout_ms,
        lock_timeout_ms=execution.write_lock_timeout_ms,
        approval_ttl_s=execution.approval_ttl_s,
        sample_rows=execution.preview_rows,
    )


def tables_of(sql: str, info: ConnectionInfo) -> set[str]:
    """Every table the statement names, as `schema.name`. A MongoDB change names one collection:
    the guard allows no other in its filter or its values."""
    if info.dialect == "mongodb":
        return {f"{info.default_schema}.{json.loads(sql)['collection']}"}
    dialect = "mysql" if info.dialect == "mysql" else "postgres"
    tree = sqlglot.parse_one(sql, read=dialect)
    return {f"{table.db or info.default_schema}.{table.name}" for table in tree.find_all(exp.Table)}


def _request_ids(connection: Connection, state: WriteState | None) -> list[str]:
    query = "select id from write_requests"
    values: dict[str, Any] = {"limit": LIST_LIMIT}
    if state is not None:
        query += " where state = :state"
        values["state"] = state.value
    query += " order by created_at desc, id limit :limit"
    return list(connection.execute(text(query), values).scalars())


def _load(
    engine: Engine, store: PostgresStateStore, principal: Principal, request_id: str
) -> _Context:
    request = store.write(request_id)
    if request is None:
        raise NotFound("that write request doesn't exist in this workspace")
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        policy = connection.execute(
            text("select write_policy from connections where id::text = :id"),
            {"id": request.connection_id},
        ).scalar_one_or_none()
        if policy is None:
            raise NotFound("that write request doesn't exist in this workspace")
        info = stored_info(connection, request.connection_id)
        visible = visible_tables(connection, principal, request.connection_id)
    return _Context(request=request, policy=policy, info=info, visible=visible)


def _visible(engine: Engine, principal: Principal, request_id: str) -> _Context:
    context = _load(engine, PostgresStateStore(engine, principal.tenant_id), principal, request_id)
    if not _may_see(principal, context):
        raise NotFound("that write request doesn't exist in this workspace")
    return context


def _may_see(principal: Principal, context: _Context) -> bool:
    if context.visible is None or principal.user_id == context.request.requested_by:
        return True
    return tables_of(context.request.sql, context.info) <= context.visible


def _check_approver(principal: Principal, context: _Context) -> None:
    own = principal.user_id == context.request.requested_by
    if context.policy == "second_person" and own:
        raise PermissionDenied(
            "this connection needs a second person to approve a write; ask a colleague"
        )
    if context.policy == "self_confirmation" and not own and principal.role != "admin":
        raise PermissionDenied("only the requester or an admin can approve this write")


def _flow(found: Services, principal: Principal, context: _Context) -> WriteFlow:
    if found.databases is None:
        raise ConfigError("the API can't reach customer databases", hint="Set DBSAY_MASTER_KEY.")
    engine = engine_of(found)
    connection_id = context.request.connection_id
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        sealed = load_sealed_connection(connection, principal.tenant_id, connection_id)
    store = PostgresStateStore(engine, principal.tenant_id)
    adapter = found.databases.open(sealed)
    return WriteFlow(store, connection_id, adapter, write_limits(ExecutionConfig()))


def _guard_context(found: Services, principal: Principal, context: _Context) -> GuardContext:
    """Today's schema in read-write mode, narrowed to what the executing member may see."""
    store = PostgresStateStore(engine_of(found), principal.tenant_id)
    connection_id = context.request.connection_id
    version = ready_version(store, connection_id)
    catalog = Catalog(store.tables(version), store.relationships(version))
    guard = catalog.guard_context(
        context.info.default_schema,
        ExecutionConfig().row_cap,
        context.info.dialect,
        mode="read_write",
    )
    if context.visible is None:
        return guard
    allowed = frozenset(
        TableRef(schema=name.split(".", 1)[0], name=name.split(".", 1)[1])
        for name in context.visible
        if "." in name
    )
    return replace(guard, allowed_tables=allowed)


def _out(context: _Context) -> WriteOut:
    request = context.request
    preview = request.preview
    return WriteOut(
        id=request.id,
        connection_id=request.connection_id,
        state=request.state.value,
        sql=request.sql,
        sql_hash=request.sql_hash,
        preview=PreviewOut(
            affected_rows=preview.affected_rows,
            sample_rows=[cast(dict[str, Any], plain(dict(row))) for row in preview.sample_rows],
            cascades=list(preview.cascades),
            triggers=list(preview.triggers),
        ),
        requested_by=request.requested_by,
        approved_by=request.approved_by,
        approval_kind=request.approval_kind,
        write_policy=context.policy,
        expires_at=request.expires_at,
        outcome=request.outcome.model_dump(mode="json") if request.outcome else None,
        created_at=request.created_at,
        updated_at=request.updated_at,
    )
