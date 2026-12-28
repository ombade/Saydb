"""/v1/conversations: read, rename and delete one of your own threads (LLD 15).

The list is `GET /v1/connections/{id}/conversations`.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import Connection

from dbsay_api.auth.dependencies import CurrentPrincipal, tenant_connection
from dbsay_api.connections.threads import (
    ConversationOut,
    Rename,
    ThreadOut,
    delete_thread,
    read_thread,
    rename_thread,
)

TenantConnection = Annotated[Connection, Depends(tenant_connection)]


def conversations_router() -> APIRouter:
    router = APIRouter(prefix="/v1/conversations", tags=["conversations"])

    @router.get("/{conversation_id}")
    def show(
        conversation_id: str, principal: CurrentPrincipal, connection: TenantConnection
    ) -> ConversationOut:
        """Every question in the thread and what came of it, without result rows."""
        return read_thread(connection, principal, conversation_id)

    @router.patch("/{conversation_id}")
    def rename(
        conversation_id: str,
        change: Rename,
        principal: CurrentPrincipal,
        connection: TenantConnection,
    ) -> ThreadOut:
        return rename_thread(connection, principal, conversation_id, change.title)

    @router.delete("/{conversation_id}", status_code=204)
    def remove(
        conversation_id: str, principal: CurrentPrincipal, connection: TenantConnection
    ) -> None:
        """Remove the thread and its turns. Traces and write requests stay."""
        delete_thread(connection, principal, conversation_id)

    return router
