"""Demo mode (LLD 21.3): the sample database for every workspace, a model-reply cache, and the
public `GET /v1/info` the web app reads before sign-in."""

import threading
from collections import OrderedDict
from typing import Annotated, Any

from dbsay.errors import PermissionDenied
from dbsay.llm.base import LLMClient, LLMResponse, Message, ToolSpec
from dbsay.llm.budget import QuestionBudget
from dbsay.llm.cache import cache_key, replay
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel

from dbsay_api.auth.dependencies import Principal, engine_of, require_role
from dbsay_api.connections.ingestion import (
    ConnectionDetail,
    IngestRequest,
    connection_detail,
    start_ingestion,
)
from dbsay_api.connections.records import NewConnection, create_connection, list_connections
from dbsay_api.jobs import jobs_of
from dbsay_api.limits import check_daily_address
from dbsay_api.platform_db import tenant_transaction
from dbsay_api.services import Services, databases_of, services
from dbsay_api.settings import ApiSettings

Found = Annotated[Services, Depends(services)]
Admin = Annotated[Principal, Depends(require_role("admin"))]


class MemoryCachedLLM:
    """Keeps the last `entries` replies in memory, keyed by everything that decides a reply.

    In the demo every workspace reads the same sample, so the table descriptions and the
    answers to the "try these" questions repeat from one visitor to the next. A hit costs no
    model call and still counts against the question's budget (see `replay`). Two workspaces
    share a reply only when their prompts are identical, so a hit tells a workspace nothing
    its own prompt didn't hold. Replies never hold result rows: rows don't go to the model.
    """

    def __init__(self, client: LLMClient, entries: int) -> None:
        self._client = client
        self._entries = entries
        self._replies: OrderedDict[str, LLMResponse] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    @property
    def identity(self) -> dict[str, Any]:
        return self._client.identity

    def complete(
        self,
        messages: list[Message],
        *,
        budget: QuestionBudget,
        tools: list[ToolSpec] | None = None,
        response_schema: type[BaseModel] | None = None,
        model: str | None = None,
    ) -> LLMResponse:
        key = cache_key(self._client.identity, messages, tools, response_schema, model)
        with self._lock:
            stored = self._replies.get(key)
            if stored is not None:
                self._replies.move_to_end(key)
                self.hits += 1
        if stored is not None:
            return replay(stored, messages, budget, response_schema)
        # The call is outside the lock, so one slow reply doesn't hold up every question.
        response = self._client.complete(
            messages, budget=budget, tools=tools, response_schema=response_schema, model=model
        )
        with self._lock:
            self.misses += 1
            self._replies[key] = response.model_copy(update={"parsed": None})
            while len(self._replies) > self._entries:
                self._replies.popitem(last=False)
        return response


def refuse_own_database(settings: ApiSettings) -> None:
    """In demo mode, connecting a database other than the sample needs `allow_byodb`.
    Raises PermissionDenied."""
    if settings.demo and not settings.allow_byodb:
        raise PermissionDenied(
            "this demo connects only to its sample database",
            hint="Use the sample connection, or run dbsay yourself to connect your own database.",
        )


def connect_sample(
    found: Services, principal: Principal, address: str
) -> tuple[ConnectionDetail, bool]:
    """The workspace's sample connection, created and read if it has none yet.

    Returns the connection with its latest job, and whether it was created now. Only a new
    connection counts against the address's daily limit. Raises PermissionDenied outside demo
    mode, RateLimited, and what creating a connection raises.
    """
    settings = found.settings
    if not settings.demo or settings.sample_read_dsn is None:
        raise PermissionDenied("the sample database is offered only in demo mode")
    engine = engine_of(found)
    databases = databases_of(found)
    with found.demo_locks.lock(principal.tenant_id):
        with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
            existing = [c for c in list_connections(connection) if c.name == settings.sample_name]
        if existing:
            return connection_detail(engine, principal, existing[0].id), False
        check_daily_address(
            found.buckets, "sample", address, settings.demo_samples_per_day_address, "sample reads"
        )
        assert found.keys is not None  # noqa: S101 - databases_of checked it
        new = NewConnection(
            name=settings.sample_name,
            read_dsn=settings.sample_read_dsn,
            write_dsn=settings.sample_write_dsn,
            # One visitor per workspace, so there is no second person to approve.
            write_policy="self_confirmation",
        )
        created = create_connection(
            engine,
            found.keys,
            databases,
            principal,
            new,
            refuse_insecure=settings.refuse_insecure_credentials,
        )
        start_ingestion(
            engine,
            databases,
            jobs_of(found).for_tenant(principal.tenant_id),
            principal,
            created.id,
            IngestRequest(schemas=list(settings.sample_schemas), confirm=True),
            can_describe=found.llm is not None,
        )
        return connection_detail(engine, principal, created.id), True


class Info(BaseModel):
    """What the web app needs before sign-in. `try_these` is empty outside demo mode."""

    mode: str
    connect_own_database: bool
    sample_name: str | None
    try_these: list[str]


def info_of(settings: ApiSettings) -> Info:
    return Info(
        mode=settings.mode,
        connect_own_database=not settings.demo or settings.allow_byodb,
        sample_name=settings.sample_name if settings.demo else None,
        try_these=list(settings.try_these) if settings.demo else [],
    )


def demo_router() -> APIRouter:
    router = APIRouter(tags=["demo"])

    @router.get("/v1/info")
    def info(found: Found) -> Info:
        """Public: whether this is the demo, and the questions it suggests."""
        return info_of(found.settings)

    @router.post("/v1/demo/sample")
    def sample(
        principal: Admin, found: Found, http: Request, response: Response
    ) -> ConnectionDetail:
        """Connect the workspace to the sample database and start reading it (201), or return
        the sample connection it already has (200)."""
        address = http.client.host if http.client else "unknown"
        detail, created = connect_sample(found, principal, address)
        response.status_code = 201 if created else 200
        return detail

    return router
