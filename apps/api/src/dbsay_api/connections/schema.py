"""The stored schema of a connection: what members may see of it, and the edits admins make.

An edit changes the active version in place and indexes the table again, so the next question
already uses it. A refresh keeps it: ingestion reuses the record of a table whose structure
didn't change, and carries relationship decisions over (`keep_decisions`).

Who sees which table: admins see all of them; an analyst sees only the tables listed for them in
`table_permissions`, none until an admin grants some (P3-11 adds the endpoints to do that).
"""

import hashlib
import json
from collections.abc import Iterable
from typing import Any

from dbsay.embeddings.base import Embedder
from dbsay.errors import IngestionIncomplete, NotFound
from dbsay.ingestion.chunker import chunk_table
from dbsay.ingestion.pipeline import ready_version, save_with_vectors
from dbsay.models import Pii, Relationship, TableRecord
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine, text

from dbsay_api.auth.dependencies import Principal
from dbsay_api.connections.records import get_connection
from dbsay_api.errors import InvalidRequest
from dbsay_api.platform_db import tenant_transaction
from dbsay_api.store import PostgresStateStore
from dbsay_api.worker.ingestion import INGEST

MAX_DESCRIPTION = 2_000


class ColumnOut(BaseModel):
    """`distinct_values` is None for personal columns: their values are never read."""

    name: str
    data_type: str
    nullable: bool
    comment: str | None
    pii: Pii
    distinct_values: list[str] | None


class TableOut(BaseModel):
    ref: str
    kind: str
    description: str | None
    description_source: str
    grain: str | None
    terms: list[str]
    comment: str | None
    row_estimate: int | None
    primary_key: list[str]
    columns: list[ColumnOut]


class RelationshipOut(BaseModel):
    """`confirmed` is the admin's decision on an inferred one: None until they make it."""

    id: str
    source: str
    source_columns: list[str]
    target: str
    target_columns: list[str]
    kind: str
    confidence: float
    confirmed: bool | None


class SchemaOut(BaseModel):
    version: str
    tables: list[TableOut]
    relationships: list[RelationshipOut]


class TableEdit(BaseModel):
    """Leave a field out to keep it. An empty description clears it, and the next refresh
    describes the table again."""

    model_config = ConfigDict(extra="forbid")

    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION)
    pii: dict[str, Pii] | None = Field(default=None, max_length=1_000)


class RelationshipDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmed: bool


def view_schema(engine: Engine, principal: Principal, connection_id: str) -> SchemaOut:
    """Raises NotFound, and IngestionIncomplete if the schema hasn't been read yet."""
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        found = get_connection(connection, connection_id).id
        visible = visible_tables(connection, principal, found)
    store = PostgresStateStore(engine, principal.tenant_id)
    version = ready_version(store, found)
    tables = [table for table in store.tables(version) if _sees(visible, str(table.ref))]
    links = [
        link
        for link in store.relationships(version)
        if _sees(visible, str(link.source)) and _sees(visible, str(link.target))
    ]
    return SchemaOut(
        version=version,
        tables=[_table_out(table) for table in tables],
        relationships=[_link_out(link) for link in links],
    )


def visible_tables(
    connection: Connection, principal: Principal, connection_id: str
) -> frozenset[str] | None:
    """The tables this member may see, as `schema.name`; None means all of them."""
    if principal.role == "admin":
        return None
    rows = connection.execute(
        text(
            "select table_ref from table_permissions"
            " where connection_id = cast(:connection as uuid) and user_id = cast(:user as uuid)"
        ),
        {"connection": connection_id, "user": principal.user_id},
    ).scalars()
    return frozenset(rows)


def edit_table(
    engine: Engine,
    embedder: Embedder,
    principal: Principal,
    connection_id: str,
    table_ref: str,
    edit: TableEdit,
) -> TableOut:
    """Change a table's description or its columns' personal-data flags, and index it again.

    A column marked personal loses its stored values. Raises NotFound, InvalidRequest for a
    column the table doesn't have, and IngestionIncomplete while a refresh is running.
    """
    store, version, found = _editable(engine, principal, connection_id)
    table = _find_table(store.tables(version), table_ref)
    edited = _apply(table, edit)
    store.save_tables(version, [edited])
    _index_again(store, embedder, version, edited)
    details = {"table": table_ref, "description": edit.description is not None, "pii": edit.pii}
    _audit(engine, principal, "schema.table_edited", found, details)
    return _table_out(edited)


def decide_relationship(
    engine: Engine,
    embedder: Embedder,
    principal: Principal,
    connection_id: str,
    relationship_id: str,
    decision: RelationshipDecision,
) -> RelationshipOut:
    """Confirm or remove an inferred relationship. A removed one is left out of retrieval and
    join paths, and stays removed after a refresh. Raises NotFound, InvalidRequest for a declared
    one, and IngestionIncomplete while a refresh is running."""
    store, version, found = _editable(engine, principal, connection_id)
    links = store.relationships(version)
    index = next((n for n, link in enumerate(links) if link_id(link) == relationship_id), None)
    if index is None:
        raise NotFound("that relationship doesn't exist in this schema")
    if links[index].kind != "inferred":
        raise InvalidRequest("a declared relationship comes from the database and stays")
    links[index] = links[index].model_copy(update={"confirmed": decision.confirmed})
    store.save_relationships(version, links)
    source = _find_table(store.tables(version), str(links[index].source))
    _index_again(store, embedder, version, source)
    details = {"relationship": relationship_id, "confirmed": decision.confirmed}
    _audit(engine, principal, "schema.relationship_decided", found, details)
    return _link_out(links[index])


def link_id(link: Relationship) -> str:
    """A stable id for a relationship, the same in every version that has it."""
    key = json.dumps([str(link.source), link.source_columns, str(link.target), link.target_columns])
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def _editable(
    engine: Engine, principal: Principal, connection_id: str
) -> tuple[PostgresStateStore, str, str]:
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        found = get_connection(connection, connection_id).id
    store = PostgresStateStore(engine, principal.tenant_id)
    running = store.latest_job(found, INGEST)
    if running is not None and running.active:
        # The refresh started from the schema as it was, and would undo the edit.
        raise IngestionIncomplete("a refresh is running; edit the schema after it finishes")
    return store, ready_version(store, found), found


def _find_table(tables: Iterable[TableRecord], table_ref: str) -> TableRecord:
    for table in tables:
        if str(table.ref) == table_ref:
            return table
    raise NotFound("that table isn't in this schema")


def _apply(table: TableRecord, edit: TableEdit) -> TableRecord:
    changes: dict[str, Any] = {}
    if edit.description is not None:
        cleared = not edit.description.strip()
        changes["description"] = None if cleared else edit.description.strip()
        changes["description_source"] = "none" if cleared else "user"
    if edit.pii is not None:
        names = {column.name for column in table.columns}
        unknown = sorted(set(edit.pii) - names)
        if unknown:
            raise InvalidRequest(f"{table.ref} has no column {unknown[0]}")
        changes["columns"] = tuple(
            column.model_copy(update=_pii_change(edit.pii[column.name]))
            if column.name in edit.pii
            else column
            for column in table.columns
        )
    return table.model_copy(update=changes)


def _pii_change(pii: Pii) -> dict[str, Any]:
    if pii == "none":
        return {"pii": pii}
    return {"pii": pii, "distinct_values": None, "values_complete": False}


def _index_again(
    store: PostgresStateStore, embedder: Embedder, version: str, table: TableRecord
) -> None:
    links = [link for link in store.relationships(version) if link.source == table.ref]
    save_with_vectors(store, embedder, version, list(chunk_table(table, links)))


def _audit(
    engine: Engine, principal: Principal, action: str, subject: str, details: dict[str, Any]
) -> None:
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        connection.execute(
            text(
                "insert into audit_log (tenant_id, actor, action, subject, details)"
                " values (:tenant, :actor, :action, :subject, cast(:details as jsonb))"
            ),
            {
                "tenant": principal.tenant_id,
                "actor": principal.user_id,
                "action": action,
                "subject": subject,
                "details": json.dumps(details),
            },
        )


def _sees(visible: frozenset[str] | None, table_ref: str) -> bool:
    return visible is None or table_ref in visible


def _table_out(table: TableRecord) -> TableOut:
    return TableOut(
        ref=str(table.ref),
        kind=table.kind,
        description=table.description,
        description_source=table.description_source,
        grain=table.grain,
        terms=list(table.terms),
        comment=table.comment,
        row_estimate=table.row_estimate,
        primary_key=list(table.primary_key),
        columns=[
            ColumnOut(
                name=column.name,
                data_type=column.data_type,
                nullable=column.nullable,
                comment=column.comment,
                pii=column.pii,
                distinct_values=list(column.distinct_values)
                if column.distinct_values is not None and column.pii == "none"
                else None,
            )
            for column in table.columns
        ],
    )


def _link_out(link: Relationship) -> RelationshipOut:
    return RelationshipOut(
        id=link_id(link),
        source=str(link.source),
        source_columns=list(link.source_columns),
        target=str(link.target),
        target_columns=list(link.target_columns),
        kind=link.kind,
        confidence=link.confidence,
        confirmed=link.confirmed,
    )
