"""/v1/conversations: a person's own question history (LLD 15)."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import Connection

from dbsay_api.auth.dependencies import CurrentPrincipal, engine_of, tenant_connection
from dbsay_api.connections.ask import owner_of
from dbsay_api.services import Services, services
from dbsay_api.store import PostgresStateStore

MAX_TURNS = 200


class TurnOut(BaseModel):
    """The standalone question and its SQL. Result rows are never kept."""

    question: str
    sql: str


class ConversationOut(BaseModel):
    id: str
    connection_id: str
    turns: list[TurnOut]


def conversations_router() -> APIRouter:
    router = APIRouter(prefix="/v1/conversations", tags=["conversations"])

    @router.get("/{conversation_id}")
    def show(
        conversation_id: str,
        principal: CurrentPrincipal,
        connection: Annotated[Connection, Depends(tenant_connection)],
        found: Annotated[Services, Depends(services)],
    ) -> ConversationOut:
        """Only the person who started it sees it."""
        connection_id = owner_of(connection, principal, conversation_id)
        store = PostgresStateStore(engine_of(found), principal.tenant_id)
        turns = store.turns(connection_id, conversation_id, MAX_TURNS)
        return ConversationOut(
            id=conversation_id,
            connection_id=connection_id,
            turns=[TurnOut(question=turn.question, sql=turn.sql) for turn in turns],
        )

    return router
