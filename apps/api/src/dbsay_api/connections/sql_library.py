"""What the SQL editor keeps for each person: the statements they ran and the ones they saved.

Both hold SQL as it was typed, never rows. A row-level security policy on the person as well as
the workspace keeps them private: another member, an admin included, finds nothing (LLD 14.2).
"""

from datetime import datetime
from typing import Annotated
from uuid import UUID, uuid4

from dbsay.errors import NotFound
from dbsay.guard.rules import MAX_BYTES
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from dbsay_api.auth.dependencies import Principal
from dbsay_api.connections.records import get_connection
from dbsay_api.errors import AlreadyExists, InvalidRequest

HISTORY_LIMIT = 200  # per person and connection; older entries are deleted
SAVED_LIMIT = 200  # per person and connection

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class Run(BaseModel):
    """A statement the guard let through. `outcome` is `ok` or the error's code."""

    sql: str
    outcome: str
    row_count: int | None
    elapsed_ms: int | None


class HistoryEntry(Run):
    id: int
    ran_at: datetime


class SavedQueryIn(BaseModel):
    """Saved as typed, not checked: it may be unfinished, and running it checks it."""

    model_config = ConfigDict(extra="forbid")

    name: Name
    sql: str = Field(min_length=1, max_length=MAX_BYTES)

    @field_validator("sql")
    @classmethod
    def _storable(cls, value: str) -> str:
        if "\0" in value:
            raise ValueError("the statement has a NUL character")
        if len(value.encode()) > MAX_BYTES:
            raise ValueError(f"the statement is longer than {MAX_BYTES // 1024} KB")
        return value


class SavedQueryRename(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name


class SavedQueryOut(BaseModel):
    id: str
    name: str
    sql: str
    created_at: datetime
    updated_at: datetime


def add_to_history(
    connection: Connection, principal: Principal, connection_id: str, run: Run
) -> None:
    """Add one run and drop the person's oldest ones over HISTORY_LIMIT."""
    connection.execute(
        text(
            "insert into sql_history"
            " (tenant_id, user_id, connection_id, sql, outcome, row_count, elapsed_ms)"
            " values (:tenant, :user, :connection, :sql, :outcome, :row_count, :elapsed_ms)"
        ),
        {**_owner(principal, connection_id), **run.model_dump()},
    )
    connection.execute(
        text(
            "delete from sql_history where user_id = :user and connection_id = :connection"
            " and id <= (select id from sql_history"
            " where user_id = :user and connection_id = :connection"
            " order by id desc offset :kept limit 1)"
        ),
        {"user": principal.user_id, "connection": connection_id, "kept": HISTORY_LIMIT},
    )


def list_history(
    connection: Connection, principal: Principal, connection_id: str, before: int | None, limit: int
) -> list[HistoryEntry]:
    """The caller's own runs, newest first. Raises NotFound for an unknown connection."""
    found = get_connection(connection, connection_id).id
    rows = connection.execute(
        text(
            "select id, sql, outcome, row_count, elapsed_ms, ran_at from sql_history"
            " where user_id = :user and connection_id = :connection"
            " and (cast(:before as bigint) is null or id < :before)"
            " order by id desc limit :limit"
        ),
        {"user": principal.user_id, "connection": found, "before": before, "limit": limit},
    ).all()
    return [HistoryEntry.model_validate(row._asdict()) for row in rows]


def clear_history(connection: Connection, principal: Principal, connection_id: str) -> None:
    """Delete all the caller's runs on this connection. Raises NotFound."""
    found = get_connection(connection, connection_id).id
    connection.execute(
        text("delete from sql_history where user_id = :user and connection_id = :connection"),
        {"user": principal.user_id, "connection": found},
    )


def forget_run(
    connection: Connection, principal: Principal, connection_id: str, entry_id: int
) -> None:
    """Delete one of the caller's runs. Raises NotFound, also for someone else's."""
    found = get_connection(connection, connection_id).id
    deleted = connection.execute(
        text(
            "delete from sql_history"
            " where id = :id and user_id = :user and connection_id = :connection"
        ),
        {"id": entry_id, "user": principal.user_id, "connection": found},
    )
    if deleted.rowcount == 0:
        raise NotFound("there is no such query in your history")


def list_saved(
    connection: Connection, principal: Principal, connection_id: str
) -> list[SavedQueryOut]:
    """The caller's saved queries by name. Raises NotFound for an unknown connection."""
    found = get_connection(connection, connection_id).id
    rows = connection.execute(
        text(
            "select id::text as id, name, sql, created_at, updated_at from saved_queries"
            " where user_id = :user and connection_id = :connection order by lower(name)"
        ),
        {"user": principal.user_id, "connection": found},
    ).all()
    return [SavedQueryOut.model_validate(row._asdict()) for row in rows]


def save_query(
    connection: Connection, principal: Principal, connection_id: str, new: SavedQueryIn
) -> SavedQueryOut:
    """Raises NotFound, AlreadyExists for a name in use (case ignored), and InvalidRequest at
    SAVED_LIMIT."""
    found = get_connection(connection, connection_id).id
    owner = _owner(principal, found)
    count = connection.execute(
        text("select count(*) from saved_queries where user_id = :user and connection_id = :c"),
        {"user": principal.user_id, "c": found},
    ).scalar_one()
    if count >= SAVED_LIMIT:
        raise InvalidRequest(
            f"you have {SAVED_LIMIT} saved queries on this connection, the most it keeps",
            hint="Delete one you no longer need.",
        )
    row = connection.execute(
        text(
            "insert into saved_queries (id, tenant_id, user_id, connection_id, name, sql)"
            " values (:id, :tenant, :user, :connection, :name, :sql)"
            " on conflict do nothing returning id::text as id, name, sql, created_at, updated_at"
        ),
        {"id": str(uuid4()), **owner, "name": new.name, "sql": new.sql},
    ).one_or_none()
    if row is None:
        raise _name_taken(new.name)
    return SavedQueryOut.model_validate(row._asdict())


def rename_saved(
    connection: Connection, principal: Principal, connection_id: str, query_id: str, name: str
) -> SavedQueryOut:
    """Raises NotFound, also for someone else's query, and AlreadyExists for a name in use."""
    found = get_connection(connection, connection_id).id
    try:
        row = connection.execute(
            text(
                "update saved_queries set name = :name, updated_at = now()"
                " where id = :id and user_id = :user and connection_id = :connection"
                " returning id::text as id, name, sql, created_at, updated_at"
            ),
            {
                "id": _query_id(query_id),
                "user": principal.user_id,
                "connection": found,
                "name": name,
            },
        ).one_or_none()
    except IntegrityError:  # the unique index on the name is the only one an update can break
        raise _name_taken(name) from None
    if row is None:
        raise _no_query()
    return SavedQueryOut.model_validate(row._asdict())


def delete_saved(
    connection: Connection, principal: Principal, connection_id: str, query_id: str
) -> None:
    """Raises NotFound, also for someone else's query."""
    found = get_connection(connection, connection_id).id
    deleted = connection.execute(
        text(
            "delete from saved_queries"
            " where id = :id and user_id = :user and connection_id = :connection"
        ),
        {"id": _query_id(query_id), "user": principal.user_id, "connection": found},
    )
    if deleted.rowcount == 0:
        raise _no_query()


def _owner(principal: Principal, connection_id: str) -> dict[str, str]:
    return {
        "tenant": principal.tenant_id,
        "user": principal.user_id,
        "connection": connection_id,
    }


def _query_id(query_id: str) -> str:
    try:
        return str(UUID(query_id))
    except ValueError:
        raise _no_query() from None


def _no_query() -> NotFound:
    return NotFound("you have no saved query with that id")


def _name_taken(name: str) -> AlreadyExists:
    return AlreadyExists(f"you already have a saved query named {name!r}")
