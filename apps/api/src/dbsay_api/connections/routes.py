"""/v1/connections (LLD 15)."""

from typing import Annotated

from dbsay.errors import ConfigError
from fastapi import APIRouter, Depends, Response
from sqlalchemy import Connection

from dbsay_api.auth.dependencies import (
    CurrentPrincipal,
    Principal,
    engine_of,
    require_role,
    tenant_connection,
)
from dbsay_api.connections.ingestion import IngestOut, IngestRequest, start_ingestion
from dbsay_api.connections.records import (
    ConnectionOut,
    NewConnection,
    create_connection,
    delete_connection,
    get_connection,
    list_connections,
)
from dbsay_api.databases import DatabaseOpener
from dbsay_api.jobs import jobs_of
from dbsay_api.services import Services, services

Found = Annotated[Services, Depends(services)]
Admin = Annotated[Principal, Depends(require_role("admin"))]
TenantConnection = Annotated[Connection, Depends(tenant_connection)]


def _databases(found: Services) -> DatabaseOpener:
    if found.databases is None or found.keys is None:
        raise ConfigError(
            "the API can't reach customer databases",
            hint="Set DBSAY_MASTER_KEY, and DBSAY_API_REDIS_URL to use the executor.",
        )
    return found.databases


def connections_router() -> APIRouter:
    router = APIRouter(prefix="/v1/connections", tags=["connections"])

    @router.post("", status_code=201)
    def create(new: NewConnection, principal: Admin, found: Found) -> ConnectionOut:
        """Check the address, the connection and the read credential's privileges, then store
        the connection with its DSNs encrypted. A credential that can change data is stored
        with a warning and a script that makes a select-only role, unless the API refuses it."""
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

    @router.get("")
    def list_all(principal: CurrentPrincipal, connection: TenantConnection) -> list[ConnectionOut]:
        return list_connections(connection)

    @router.get("/{connection_id}")
    def show(
        connection_id: str, principal: CurrentPrincipal, connection: TenantConnection
    ) -> ConnectionOut:
        return get_connection(connection, connection_id)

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

    @router.delete("/{connection_id}", status_code=204)
    def remove(connection_id: str, principal: Admin, connection: TenantConnection) -> Response:
        delete_connection(connection, principal, connection_id)
        return Response(status_code=204)

    return router
