"""POST /v1/connections/{id}/ask: a question answered as server-sent events (LLD 15).

Events, in order: `started`, `rewritten`, `retrieved`, `sql`, then `rows`, `warnings`, `done`
for an answer; or one of `clarification`, `refusal`, `write_proposal`, `error`, which end the
stream. Everything that can fail before the question runs (unknown connection, no schema yet,
no model) fails as a normal JSON error instead.

The question runs on its own thread and reports its stages through the SDK's `on_step`. If the
client goes away, the stream stops; the question finishes in the background and its trace is
still saved.
"""

import json
import logging
import queue
import threading
import time
import zoneinfo
from collections.abc import Callable, Generator, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from dbsay import DbSay, DbSayConfig
from dbsay.adapters.base import ConnectionInfo
from dbsay.errors import ConfigError, DbSayError, NotFound, StateStoreFailed
from dbsay.ids import new_id
from dbsay.ingestion.pipeline import ready_version
from dbsay.models import TableRef
from dbsay.observability.trace import Span
from dbsay.types import Answer, Clarification, Refusal, SchemaAnswer, WriteProposal
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from dbsay_api.auth.dependencies import Principal, engine_of
from dbsay_api.connections.records import get_connection
from dbsay_api.connections.schema import visible_tables
from dbsay_api.connections.threads import TurnRecord, get_thread, record_turn, start_thread, turn_of
from dbsay_api.credentials import SealedConnection, load_sealed_connection
from dbsay_api.limits import record_usage, reserve_question, utc_day
from dbsay_api.platform_db import tenant_transaction
from dbsay_api.services import Services, databases_of
from dbsay_api.store import PostgresStateStore
from dbsay_api.worker.remote import schema_read_context
from dbsay_api.worker.wire import plain

logger = logging.getLogger(__name__)

KEEPALIVE_S = 15  # a comment line this often keeps proxies from closing a quiet stream
STREAM_LIMIT_S = 180  # past the question's own deadline, for slow model retries
# The API never holds a customer DSN; DbSay's configuration wants one, and this one is never used.
NO_DSN = SecretStr("postgresql://executor.invalid/remote")

Result = Answer | SchemaAnswer | Clarification | Refusal | WriteProposal
Event = tuple[str, Any]


class Timezoned(BaseModel):
    """A request that counts days in the caller's time zone."""

    model_config = ConfigDict(extra="forbid")

    timezone: str = Field(default="UTC", max_length=64)

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, value: str) -> str:
        # Checked here so a bad zone is a 422 on the request, not a failed question later.
        try:
            zoneinfo.ZoneInfo(value)
        except (zoneinfo.ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError(
                f"unknown timezone {value!r}; use an IANA name like 'Europe/Paris'"
            ) from error
        return value


class AskRequest(Timezoned):
    """Without `conversation_id` a new conversation starts; its id comes in `started`."""

    question: str = Field(min_length=1, max_length=2_000)
    conversation_id: str | None = Field(default=None, min_length=1, max_length=64)


@dataclass(frozen=True)
class Access:
    """What a caller may ask one connection."""

    connection_id: str
    sealed: SealedConnection
    info: ConnectionInfo
    visible: frozenset[str] | None


@dataclass(frozen=True)
class Asking:
    """An SDK client for one request. `close` lets go of the customer database."""

    client: DbSay
    store: PostgresStateStore
    close: Callable[[], None]


def question_access(
    found: Services, connection: Connection, principal: Principal, connection_id: str
) -> Access:
    """Raises ConfigError without a model, and NotFound."""
    if found.llm is None or found.llm_config is None or found.embedder is None:
        raise ConfigError(
            "the API has no model for questions",
            hint="Set DBSAY_API_LLM_BASE_URL, DBSAY_API_LLM_API_KEY and DBSAY_API_LLM_MODEL.",
        )
    if found.databases is None:
        raise ConfigError("the API can't reach customer databases", hint="Set DBSAY_MASTER_KEY.")
    found_id = get_connection(connection, connection_id).id
    return Access(
        connection_id=found_id,
        sealed=load_sealed_connection(connection, principal.tenant_id, found_id),
        info=stored_info(connection, found_id),
        visible=visible_tables(connection, principal, found_id),
    )


def open_client(found: Services, principal: Principal, access: Access) -> Asking:
    """Raises IngestionIncomplete before the schema is read. `question_access` came first, so
    the model and the databases are there."""
    assert found.llm_config is not None  # noqa: S101 - question_access checked it
    store = PostgresStateStore(engine_of(found), principal.tenant_id)
    ready_version(store, access.connection_id)
    config = DbSayConfig(read_dsn=NO_DSN, llm=found.llm_config)
    adapter = databases_of(found).open(
        access.sealed,
        schema_read_context(store, access.connection_id, access.info, config.execution.row_cap),
    )
    client = DbSay(
        config,
        adapter,
        access.info,
        llm=found.llm,
        embedder=found.embedder,
        store=store,
        connection_name=access.connection_id,
    )
    return Asking(client, store, adapter.close)


def prepare_question(
    found: Services, principal: Principal, connection_id: str, request: AskRequest
) -> Iterator[str]:
    """Check everything a question needs, then return its event stream.

    Raises NotFound, IngestionIncomplete and ConfigError before the stream starts.
    """
    engine = engine_of(found)
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        access = question_access(found, connection, principal, connection_id)
        conversation = _conversation(connection, principal, access.connection_id, request)
    asking = open_client(found, principal, access)
    client, store = asking.client, asking.store
    trace_id = new_id()
    reserve_question(engine, principal.tenant_id, found.settings, utc_day(found.clock()))

    def run(on_step: Callable[[Span], None]) -> Result:
        standalone: str | None = None

        def watch(span: Span) -> None:
            nonlocal standalone
            if span.name == "rewrite":
                standalone = _text(span.outputs.get("standalone_question"))
            on_step(span)

        try:
            result = client.ask(
                request.question,
                conversation_id=conversation,
                timezone=request.timezone,
                caller=principal.user_id,
                allowed_tables=table_refs(access.visible),
                on_step=watch,
                trace_id=trace_id,
            )
            # Before the last events go out, so a client that reads the thread on `done` finds it.
            turn = turn_of(request.question, standalone, result, trace_id)
            _keep_turn(engine, principal, conversation, turn)
            return result
        finally:
            count_usage(found, principal, store, trace_id)

    started = {"trace_id": trace_id, "conversation_id": conversation}
    return stream_events(run, started, on_close=asking.close)


def _keep_turn(engine: Engine, principal: Principal, conversation: str, turn: TurnRecord) -> None:
    """Add the turn to the thread. Like the usage below, a failure is logged, not raised."""
    try:
        with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
            record_turn(connection, principal.tenant_id, conversation, turn)
    except SQLAlchemyError as error:
        logger.warning(
            "turn not recorded",
            extra={"trace_id": turn.trace_id, "error": type(error).__name__},
        )


def count_usage(
    found: Services, principal: Principal, store: PostgresStateStore, trace_id: str
) -> None:
    """Add the question's tokens to today's budget. A failure here must not turn an answer into
    an error, so it is logged instead."""
    try:
        trace = store.trace(trace_id)
        if trace is not None:
            record_usage(engine_of(found), principal.tenant_id, trace, utc_day(found.clock()))
    except (SQLAlchemyError, StateStoreFailed) as error:
        logger.warning("usage not recorded", extra={"trace_id": trace_id, "error": type(error)})


def stream_events(
    run: Callable[[Callable[[Span], None]], Result],
    started: Mapping[str, Any],
    *,
    on_close: Callable[[], None] = lambda: None,
    keepalive_s: float = KEEPALIVE_S,
    limit_s: float = STREAM_LIMIT_S,
) -> Generator[str]:
    """Run the question on a thread and yield its events as SSE text."""
    events: queue.Queue[Event | None] = queue.Queue()

    def on_step(span: Span) -> None:
        for event in span_events(span):
            events.put(event)

    def work() -> None:
        try:
            result = run(on_step)
            for event in outcome_events(result):
                events.put(event)
        except DbSayError as error:
            events.put(("error", _error(error.code, error.message, error.hint)))
        except Exception as error:
            # The type only: the text may quote a row or a connection string.
            logger.error("question failed with %s", type(error).__name__)
            events.put(("error", _error("internal_error", "something went wrong", None)))
        finally:
            events.put(None)
            on_close()

    threading.Thread(target=work, name="dbsay-ask", daemon=True).start()
    yield sse("started", dict(started))
    deadline = time.monotonic() + limit_s
    while True:
        try:
            item = events.get(timeout=min(keepalive_s, max(deadline - time.monotonic(), 0.01)))
        except queue.Empty:
            if time.monotonic() >= deadline:
                yield sse("error", _error("query_timeout", "the question took too long", None))
                return
            yield ": keep-alive\n\n"
            continue
        if item is None:
            return
        yield sse(*item)


def span_events(span: Span) -> list[Event]:
    """The events a finished stage gives. Only these stages are shown."""
    outputs = span.outputs
    if span.name == "rewrite":
        return [("rewritten", {"standalone": outputs.get("standalone_question")})]
    if span.name == "retrieve":
        tables = [*_list(outputs.get("seeds")), *_list(outputs.get("bridges"))]
        return [("retrieved", {"tables": tables})]
    if span.name == "generate" and outputs.get("sql"):
        return [("sql", {"sql": outputs["sql"], "explanation": outputs.get("explanation", "")})]
    return []


def outcome_events(result: Result) -> list[Event]:
    if isinstance(result, Answer):
        rows = [[plain(value) for value in row] for row in result.rows]
        warnings = [warning.model_dump(mode="json") for warning in result.warnings]
        return [
            (
                "rows",
                {"columns": list(result.columns), "rows": rows, "truncated": result.truncated},
            ),
            ("warnings", warnings),
            (
                "done",
                {
                    "assumptions": list(result.assumptions),
                    "glossary_terms": list(result.glossary_terms_used),
                },
            ),
        ]
    if isinstance(result, SchemaAnswer):
        return [("schema_answer", result.model_dump(mode="json", exclude={"kind"}))]
    if isinstance(result, Clarification):
        return [("clarification", result.model_dump(mode="json", exclude={"kind"}))]
    if isinstance(result, Refusal):
        return [("refusal", result.model_dump(mode="json", exclude={"kind"}))]
    proposal = result.model_dump(mode="json", exclude={"kind"})
    proposal["sample_rows"] = plain(list(result.sample_rows))
    return [("write_proposal", proposal)]


def sse(name: str, data: object) -> str:
    """One event. JSON can't hold a newline unescaped, so `data` is always one line."""
    return f"event: {name}\ndata: {json.dumps(data, default=str)}\n\n"


def stored_info(connection: Connection, connection_id: str) -> ConnectionInfo:
    """What the executor found when the connection was created, so a question costs no extra
    round trip to it."""
    row = connection.execute(
        text("select dialect, privilege_report from connections where id = cast(:id as uuid)"),
        {"id": connection_id},
    ).one()
    report = row.privilege_report or {}
    return ConnectionInfo(
        dialect=row.dialect,
        server_version=str(report.get("server_version", "")),
        database=str(report.get("database", "")),
        user=str(report.get("connection_user", report.get("user", ""))),
        default_schema=str(report.get("default_schema", "public")),
    )


def _conversation(
    connection: Connection, principal: Principal, connection_id: str, request: AskRequest
) -> str:
    if request.conversation_id is None:
        return start_thread(connection, principal, connection_id, request.question)
    thread = get_thread(connection, principal, request.conversation_id)
    if thread.connection_id != connection_id:
        raise NotFound("that conversation doesn't exist")
    return thread.id


def table_refs(visible: frozenset[str] | None) -> frozenset[TableRef] | None:
    """What `visible_tables` returned, as the guard takes it: None still means every table."""
    if visible is None:
        return None
    return frozenset(
        TableRef(schema=name.split(".", 1)[0], name=name.split(".", 1)[1])
        for name in visible
        if "." in name
    )


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _list(value: object) -> list[Any]:
    return list(value) if isinstance(value, list) else []


def _error(code: str, message: str, hint: str | None) -> dict[str, Any]:
    return {"code": code, "message": message, "hint": hint}
