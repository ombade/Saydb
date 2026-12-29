"""A person's threads on a connection: the rows behind /v1/conversations (LLD 15).

A thread belongs to the person who started it. Anyone else, an admin included, gets NotFound in
the same words as for an id that doesn't exist, so ids can't be probed.

What the person sees is `conversation_turns`: every outcome, with the question as they typed it.
What the model reads for a follow-up is `messages`, which the SDK writes for answers only, those
about the schema included.
Neither holds result rows.
"""

import base64
import binascii
import unicodedata
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from dbsay.errors import NotFound
from dbsay.types import Answer, Clarification, Refusal, SchemaAnswer, WriteProposal
from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text

from dbsay_api.auth.dependencies import Principal
from dbsay_api.connections.records import get_connection
from dbsay_api.errors import InvalidRequest

DEFAULT_TITLE_LENGTH = 80  # one or two lines in a thread list
MAX_TITLE = 200
MAX_TURNS = 200
COLUMNS = "id::text as id, connection_id::text as connection_id, title, created_at, last_active_at"

Outcome = Literal["answer", "schema_answer", "clarification", "refusal", "write_proposal"]


def one_line(value: str) -> str:
    """Collapse whitespace and drop control characters; Postgres text can't hold a NUL."""
    spaced = "".join(" " if unicodedata.category(char) == "Cc" else char for char in value)
    return " ".join(spaced.split())


def _title(value: str) -> str:
    title = one_line(value)
    if not title:
        raise ValueError("the title is empty")
    return title


class Rename(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, Field(max_length=MAX_TITLE), AfterValidator(_title)]


class ThreadOut(BaseModel):
    """`last_active_at` is when the latest turn was added. Renaming doesn't change it."""

    id: str
    connection_id: str
    title: str
    created_at: datetime
    last_active_at: datetime


class ThreadPage(BaseModel):
    """Pass `next_cursor` as `cursor` for the next page. It is null on the last one."""

    conversations: list[ThreadOut]
    next_cursor: str | None


class TurnRecord(BaseModel):
    """One question and what came of it. Result rows and sample rows are never kept.

    `question` is what the person typed, `standalone_question` how it was understood. `reason` is
    why dbsay asked back or refused. `text` and `tables` belong to an answer about the schema, and
    its `options` are the questions it offered to go on with. `trace_id` is null for turns older
    than migration 0003.
    """

    question: str
    standalone_question: str
    outcome: Outcome
    sql: str | None = None
    clarifying_question: str | None = None
    options: list[str] = Field(default_factory=list)
    reason: str | None = None
    write_request_id: str | None = None
    text: str | None = None
    tables: list[str] = Field(default_factory=list)
    trace_id: str | None = None


class TurnOut(TurnRecord):
    id: int
    created_at: datetime


class ConversationOut(ThreadOut):
    """The latest turns, oldest first. `truncated` says that older ones were left out."""

    turns: list[TurnOut]
    truncated: bool


def default_title(question: str) -> str:
    """The question on one line, cut at a word."""
    title = one_line(question)
    if len(title) <= DEFAULT_TITLE_LENGTH:
        return title or "Untitled conversation"
    cut = title[: DEFAULT_TITLE_LENGTH - 1]
    words, space, _ = cut.rpartition(" ")
    # Without a space near the end it is one long word, or a language that doesn't use them.
    return (words if space and len(words) > DEFAULT_TITLE_LENGTH // 2 else cut).rstrip() + "…"


def start_thread(
    connection: Connection, principal: Principal, connection_id: str, question: str
) -> str:
    """Add an empty thread named after its first question, and return its id."""
    thread_id = str(uuid4())
    connection.execute(
        text(
            "insert into conversations (id, tenant_id, connection_id, user_id, title)"
            " values (:id, :tenant, :connection, :user, :title)"
        ),
        {
            "id": thread_id,
            "tenant": principal.tenant_id,
            "connection": connection_id,
            "user": principal.user_id,
            "title": default_title(question),
        },
    )
    return thread_id


def get_thread(connection: Connection, principal: Principal, thread_id: str) -> ThreadOut:
    """Raises NotFound unless the caller started the thread."""
    row = connection.execute(
        text(
            f"select {COLUMNS} from conversations"  # noqa: S608 - fixed text
            " where id = cast(:id as uuid) and user_id = cast(:user as uuid)"
        ),
        {"id": _uuid(thread_id), "user": principal.user_id},
    ).one_or_none()
    if row is None:
        raise _not_found()
    return ThreadOut.model_validate(row._asdict())


def list_threads(
    connection: Connection,
    principal: Principal,
    connection_id: str,
    *,
    search: str | None,
    cursor: str | None,
    limit: int,
) -> ThreadPage:
    """The caller's own threads, latest activity first.

    A thread with no turn yet is left out: asking makes the thread before the question runs, and
    one that failed has nothing to open. Raises NotFound for another workspace's connection and
    InvalidRequest for a cursor this API didn't make.
    """
    found = get_connection(connection, connection_id).id
    before_at, before_id = _read_cursor(cursor) if cursor else (None, None)
    rows = connection.execute(
        text(
            f"select {COLUMNS} from conversations c"  # noqa: S608 - fixed text
            " where connection_id = cast(:connection as uuid) and user_id = cast(:user as uuid)"
            " and exists (select 1 from conversation_turns t where t.conversation_id = c.id)"
            " and strpos(lower(title), lower(:search)) > 0"
            " and (cast(:before_at as timestamptz) is null or (last_active_at, c.id)"
            " < (cast(:before_at as timestamptz), cast(:before_id as uuid)))"
            " order by last_active_at desc, c.id desc limit :limit"
        ),
        {
            "connection": found,
            "user": principal.user_id,
            "search": one_line(search or ""),  # strpos finds an empty text in every title
            "before_at": before_at,
            "before_id": before_id,
            "limit": limit + 1,  # one more, to know whether there is a next page
        },
    ).all()
    threads = [ThreadOut.model_validate(row._asdict()) for row in rows[:limit]]
    return ThreadPage(
        conversations=threads,
        next_cursor=_write_cursor(threads[-1]) if len(rows) > limit else None,
    )


def read_thread(connection: Connection, principal: Principal, thread_id: str) -> ConversationOut:
    """The thread with its latest turns. Raises NotFound unless the caller started it."""
    thread = get_thread(connection, principal, thread_id)
    rows = connection.execute(
        text(
            "select id, created_at, record from conversation_turns"
            " where conversation_id = cast(:id as uuid) order by id desc limit :limit"
        ),
        {"id": thread.id, "limit": MAX_TURNS + 1},
    ).all()
    turns = [
        TurnOut.model_validate({**row.record, "id": row.id, "created_at": row.created_at})
        for row in reversed(rows[:MAX_TURNS])
    ]
    return ConversationOut(**thread.model_dump(), turns=turns, truncated=len(rows) > MAX_TURNS)


def rename_thread(
    connection: Connection, principal: Principal, thread_id: str, title: str
) -> ThreadOut:
    """Raises NotFound unless the caller started the thread."""
    thread = get_thread(connection, principal, thread_id)
    connection.execute(
        text("update conversations set title = :title where id = cast(:id as uuid)"),
        {"id": thread.id, "title": title},
    )
    return thread.model_copy(update={"title": title})


def delete_thread(connection: Connection, principal: Principal, thread_id: str) -> None:
    """Remove the thread, its turns and what the model remembers of it.

    Traces and write requests stay: they are the workspace's record, not the thread's. Raises
    NotFound unless the caller started the thread.
    """
    thread = get_thread(connection, principal, thread_id)
    # The thread first: this waits for a turn being recorded, whose messages then go too.
    connection.execute(
        text("delete from conversations where id = cast(:id as uuid)"), {"id": thread.id}
    )
    _delete_messages(connection, thread.id)


def record_turn(connection: Connection, tenant_id: str, thread_id: str, turn: TurnRecord) -> None:
    """Add a turn. If the thread was deleted while the question ran, nothing is kept of it."""
    exists = connection.execute(
        text(
            "update conversations set last_active_at = now()"
            " where id = cast(:id as uuid) returning id"
        ),
        {"id": thread_id},
    ).one_or_none()
    if exists is None:
        # The SDK may have added its message after the delete.
        _delete_messages(connection, thread_id)
        return
    connection.execute(
        text(
            "insert into conversation_turns (tenant_id, conversation_id, record)"
            " values (:tenant, :thread, cast(:record as jsonb))"
        ),
        {"tenant": tenant_id, "thread": thread_id, "record": turn.model_dump_json()},
    )


def turn_of(
    question: str,
    standalone: str | None,
    result: Answer | SchemaAnswer | Clarification | Refusal | WriteProposal,
    trace_id: str,
) -> TurnRecord:
    """What to keep of a result. Fields are picked one by one, so rows can't slip in."""
    turn = TurnRecord(
        question=question,
        standalone_question=standalone or question,
        outcome=result.kind,
        trace_id=trace_id,
    )
    if isinstance(result, Answer):
        return turn.model_copy(update={"sql": result.sql})
    if isinstance(result, SchemaAnswer):
        return turn.model_copy(
            update={
                "text": result.text,
                "tables": list(result.tables),
                "options": list(result.follow_ups),
            }
        )
    if isinstance(result, Clarification):
        # After a query found nothing, the options are values sampled from the column. Those are
        # kept with the schema only, where marking the column personal removes them.
        options = [] if result.reason == "logical_warning" else list(result.options)
        return turn.model_copy(
            update={
                "sql": result.sql,
                "clarifying_question": result.clarifying_question,
                "options": options,
                "reason": result.reason,
            }
        )
    if isinstance(result, Refusal):
        return turn.model_copy(update={"reason": result.reason})
    return turn.model_copy(update={"sql": result.sql, "write_request_id": result.write_request_id})


def _delete_messages(connection: Connection, thread_id: str) -> None:
    connection.execute(text("delete from messages where conversation_id = :id"), {"id": thread_id})


def _write_cursor(thread: ThreadOut) -> str:
    # Encoded, because the + of a timezone would need escaping in a query string.
    position = f"{thread.last_active_at.isoformat()} {thread.id}"
    return base64.urlsafe_b64encode(position.encode()).decode()


def _read_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        at, _, thread_id = base64.urlsafe_b64decode(cursor.encode()).decode().partition(" ")
        moment = datetime.fromisoformat(at)
        if moment.tzinfo is None:
            raise ValueError("no timezone")
        return moment, str(UUID(thread_id))
    except (binascii.Error, ValueError):
        raise InvalidRequest(
            "the cursor is not valid", hint="Use next_cursor from the previous page."
        ) from None


def _uuid(thread_id: str) -> str:
    try:
        return str(UUID(thread_id))
    except ValueError:
        raise _not_found() from None


def _not_found() -> NotFound:
    return NotFound("that conversation doesn't exist")
