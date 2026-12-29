"""/v1/connections (LLD 15)."""

from typing import Annotated

from dbsay.embeddings.base import Embedder
from dbsay.errors import ConfigError
from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import Connection

from dbsay_api.auth.dependencies import (
    CurrentPrincipal,
    Principal,
    engine_of,
    require_role,
    tenant_connection,
)
from dbsay_api.connections.ask import AskRequest, prepare_question
from dbsay_api.connections.ingestion import (
    ConnectionDetail,
    IngestOut,
    IngestRequest,
    connection_detail,
    start_ingestion,
)
from dbsay_api.connections.knowledge import (
    QueryIn,
    QueryOut,
    TermEdit,
    TermIn,
    TermOut,
    add_query,
    add_term,
    edit_term,
    list_queries,
    list_terms,
    remove_query,
    remove_term,
)
from dbsay_api.connections.permissions import (
    Grant,
    MemberTables,
    PermissionsOut,
    list_permissions,
    set_permissions,
)
from dbsay_api.connections.records import (
    CheckOut,
    ConnectionOut,
    NewConnection,
    check_connection,
    create_connection,
    delete_connection,
    list_connections,
)
from dbsay_api.connections.schema import (
    RelationshipDecision,
    RelationshipOut,
    SchemaOut,
    TableEdit,
    TableOut,
    decide_relationship,
    edit_table,
    view_schema,
)
from dbsay_api.connections.sql_editor import SqlIn, SqlOut, run_sql
from dbsay_api.connections.sql_library import (
    HISTORY_LIMIT,
    HistoryEntry,
    SavedQueryIn,
    SavedQueryOut,
    SavedQueryRename,
    clear_history,
    delete_saved,
    forget_run,
    list_history,
    list_saved,
    rename_saved,
    save_query,
)
from dbsay_api.connections.threads import MAX_TITLE, ThreadPage, list_threads
from dbsay_api.databases import DatabaseOpener
from dbsay_api.demo import refuse_own_database
from dbsay_api.jobs import jobs_of
from dbsay_api.limits import check_rate, check_sql_rate
from dbsay_api.services import Services, databases_of, services

Found = Annotated[Services, Depends(services)]
Admin = Annotated[Principal, Depends(require_role("admin"))]
TenantConnection = Annotated[Connection, Depends(tenant_connection)]


def _databases(found: Services) -> DatabaseOpener:
    return databases_of(found)


def _embedder(found: Services) -> Embedder:
    if found.embedder is None:
        raise ConfigError("the API has no embedding model", hint="Set DBSAY_API_DATABASE_URL.")
    return found.embedder


def _address(http: Request) -> str:
    return http.client.host if http.client else "unknown"


def connections_router() -> APIRouter:
    router = APIRouter(prefix="/v1/connections", tags=["connections"])

    @router.post("", status_code=201)
    def create(new: NewConnection, principal: Admin, found: Found) -> ConnectionOut:
        """Check the address, the connection and the read credential's privileges, then store
        the connection with its DSNs encrypted. A credential that can change data is stored
        with a warning and a script that makes a select-only role, unless the API refuses it."""
        refuse_own_database(found.settings)
        databases = _databases(found)
        assert found.keys is not None  # noqa: S101 - _databases checked it
        return create_connection(
            engine_of(found),
            found.keys,
            databases,
            principal,
            new,
            refuse_insecure=found.settings.refuse_insecure_credentials,
        )

    @router.post("/check")
    def check(new: NewConnection, principal: Admin, found: Found) -> CheckOut:
        """What saving would find: the server and the read credential's privileges, with the
        fix script when it can do more than read. Nothing is stored."""
        refuse_own_database(found.settings)
        databases = _databases(found)
        assert found.keys is not None  # noqa: S101 - _databases checked it
        return check_connection(
            engine_of(found),
            found.keys,
            databases,
            principal,
            new,
            refuse_insecure=found.settings.refuse_insecure_credentials,
        )

    @router.get("")
    def list_all(principal: CurrentPrincipal, connection: TenantConnection) -> list[ConnectionOut]:
        return list_connections(connection)

    @router.get("/{connection_id}")
    def show(connection_id: str, principal: CurrentPrincipal, found: Found) -> ConnectionDetail:
        return connection_detail(engine_of(found), principal, connection_id)

    @router.post("/{connection_id}/ingest")
    def start(
        connection_id: str,
        request: IngestRequest,
        principal: Admin,
        found: Found,
        response: Response,
    ) -> IngestOut:
        """Without `confirm`, the estimate only. With it, start reading the schema (202)."""
        started = start_ingestion(
            engine_of(found),
            _databases(found),
            jobs_of(found).for_tenant(principal.tenant_id),
            principal,
            connection_id,
            request,
            can_describe=found.llm is not None,
        )
        response.status_code = 202 if started.job is not None else 200
        return started

    @router.get("/{connection_id}/schema")
    def schema(connection_id: str, principal: CurrentPrincipal, found: Found) -> SchemaOut:
        """The tables and relationships of the active version that the caller may see."""
        return view_schema(engine_of(found), principal, connection_id)

    @router.patch("/{connection_id}/tables/{table_ref}")
    def edit(
        connection_id: str, table_ref: str, change: TableEdit, principal: Admin, found: Found
    ) -> TableOut:
        return edit_table(
            engine_of(found), _embedder(found), principal, connection_id, table_ref, change
        )

    @router.patch("/{connection_id}/relationships/{relationship_id}")
    def decide(
        connection_id: str,
        relationship_id: str,
        decision: RelationshipDecision,
        principal: Admin,
        found: Found,
    ) -> RelationshipOut:
        return decide_relationship(
            engine_of(found), _embedder(found), principal, connection_id, relationship_id, decision
        )

    @router.post("/{connection_id}/ask")
    def ask(
        connection_id: str,
        request: AskRequest,
        principal: CurrentPrincipal,
        found: Found,
        http: Request,
    ) -> StreamingResponse:
        """Answer a question as server-sent events; see dbsay_api.connections.ask.

        Rate limits come first, before any lookup, then the workspace's daily budget."""
        check_rate(found.buckets, found.settings, principal.user_id, _address(http))
        events = prepare_question(found, principal, connection_id, request)
        return StreamingResponse(
            events,
            media_type="text/event-stream",
            headers={"cache-control": "no-cache", "x-accel-buffering": "no"},
        )

    @router.get("/{connection_id}/conversations")
    def conversations(
        connection_id: str,
        principal: CurrentPrincipal,
        connection: TenantConnection,
        search: Annotated[
            str | None, Query(max_length=MAX_TITLE, description="part of a title, case ignored")
        ] = None,
        cursor: Annotated[
            str | None, Query(max_length=200, description="next_cursor of the previous page")
        ] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 30,
    ) -> ThreadPage:
        """The caller's own threads on this connection, latest activity first."""
        return list_threads(
            connection, principal, connection_id, search=search, cursor=cursor, limit=limit
        )

    @router.post("/{connection_id}/sql")
    def run_typed_sql(
        connection_id: str, typed: SqlIn, principal: CurrentPrincipal, found: Found, http: Request
    ) -> SqlOut:
        """Run one read-only statement the caller typed, on the tables they may see.

        A refused statement is 422 `guard_rejected` with `details.rule` and `details.hint`."""
        check_sql_rate(found.buckets, found.settings, principal.user_id, _address(http))
        return run_sql(found, principal, connection_id, typed.sql)

    @router.get("/{connection_id}/sql/history")
    def sql_history(
        connection_id: str,
        principal: CurrentPrincipal,
        connection: TenantConnection,
        before: Annotated[
            int | None, Query(ge=1, description="an entry id, for the next page")
        ] = None,
        limit: Annotated[int, Query(ge=1, le=HISTORY_LIMIT)] = 50,
    ) -> list[HistoryEntry]:
        """The caller's own statements that passed the guard, newest first."""
        return list_history(connection, principal, connection_id, before, limit)

    @router.delete("/{connection_id}/sql/history", status_code=204)
    def clear_sql_history(
        connection_id: str, principal: CurrentPrincipal, connection: TenantConnection
    ) -> Response:
        clear_history(connection, principal, connection_id)
        return Response(status_code=204)

    @router.delete("/{connection_id}/sql/history/{entry_id}", status_code=204)
    def forget_sql_run(
        connection_id: str,
        entry_id: int,
        principal: CurrentPrincipal,
        connection: TenantConnection,
    ) -> Response:
        forget_run(connection, principal, connection_id, entry_id)
        return Response(status_code=204)

    @router.get("/{connection_id}/sql/saved")
    def saved_queries(
        connection_id: str, principal: CurrentPrincipal, connection: TenantConnection
    ) -> list[SavedQueryOut]:
        """The caller's own saved queries, by name."""
        return list_saved(connection, principal, connection_id)

    @router.post("/{connection_id}/sql/saved", status_code=201)
    def add_saved_query(
        connection_id: str,
        new: SavedQueryIn,
        principal: CurrentPrincipal,
        connection: TenantConnection,
    ) -> SavedQueryOut:
        return save_query(connection, principal, connection_id, new)

    @router.patch("/{connection_id}/sql/saved/{query_id}")
    def rename_saved_query(
        connection_id: str,
        query_id: str,
        change: SavedQueryRename,
        principal: CurrentPrincipal,
        connection: TenantConnection,
    ) -> SavedQueryOut:
        return rename_saved(connection, principal, connection_id, query_id, change.name)

    @router.delete("/{connection_id}/sql/saved/{query_id}", status_code=204)
    def delete_saved_query(
        connection_id: str,
        query_id: str,
        principal: CurrentPrincipal,
        connection: TenantConnection,
    ) -> Response:
        delete_saved(connection, principal, connection_id, query_id)
        return Response(status_code=204)

    @router.get("/{connection_id}/permissions")
    def permissions(
        connection_id: str, principal: Admin, connection: TenantConnection
    ) -> PermissionsOut:
        return list_permissions(connection, connection_id)

    @router.put("/{connection_id}/permissions")
    def grant(connection_id: str, change: Grant, principal: Admin, found: Found) -> MemberTables:
        """Replace one member's tables on this connection."""
        return set_permissions(engine_of(found), principal, connection_id, change)

    @router.get("/{connection_id}/glossary")
    def glossary(connection_id: str, principal: CurrentPrincipal, found: Found) -> list[TermOut]:
        """The terms whose SQL hint names only tables the caller may see."""
        return list_terms(engine_of(found), principal, connection_id)

    @router.post("/{connection_id}/glossary", status_code=201)
    def add_glossary_term(
        connection_id: str, new: TermIn, principal: Admin, found: Found
    ) -> TermOut:
        return add_term(engine_of(found), principal, connection_id, new)

    @router.patch("/{connection_id}/glossary/{term}")
    def edit_glossary_term(
        connection_id: str, term: str, edit: TermEdit, principal: Admin, found: Found
    ) -> TermOut:
        return edit_term(engine_of(found), principal, connection_id, term, edit)

    @router.delete("/{connection_id}/glossary/{term}", status_code=204)
    def remove_glossary_term(
        connection_id: str, term: str, principal: Admin, found: Found
    ) -> Response:
        remove_term(engine_of(found), principal, connection_id, term)
        return Response(status_code=204)

    @router.get("/{connection_id}/verified-queries")
    def verified_queries(connection_id: str, principal: Admin, found: Found) -> list[QueryOut]:
        return list_queries(engine_of(found), principal, connection_id)

    @router.post("/{connection_id}/verified-queries", status_code=201)
    def add_verified_query(
        connection_id: str, new: QueryIn, principal: Admin, found: Found
    ) -> QueryOut:
        """A question with checked SQL, or `{trace_id}` to promote an answer marked right."""
        return add_query(engine_of(found), principal, connection_id, new)

    @router.delete("/{connection_id}/verified-queries/{query_id}", status_code=204)
    def remove_verified_query(
        connection_id: str, query_id: str, principal: Admin, found: Found
    ) -> Response:
        remove_query(engine_of(found), principal, connection_id, query_id)
        return Response(status_code=204)

    @router.delete("/{connection_id}", status_code=204)
    def remove(connection_id: str, principal: Admin, connection: TenantConnection) -> Response:
        delete_connection(connection, principal, connection_id)
        return Response(status_code=204)

    return router
