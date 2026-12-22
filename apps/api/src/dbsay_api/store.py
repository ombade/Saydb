"""The state store on the platform database, one tenant per instance (LLD 6.4, 14.2).

Same behaviour as the SDK's SqliteStateStore, checked by the same contract suite. Every call
runs in a transaction scoped to `tenant_id`, so row-level security limits it to that tenant
even if a query here forgot a condition.
"""

import json
import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import numpy as np
from dbsay.embeddings.base import Vectors
from dbsay.errors import StateStoreFailed, WriteConflict
from dbsay.ids import new_id
from dbsay.jobs.base import JobStatus
from dbsay.models import (
    Chunk,
    GlossaryTerm,
    Relationship,
    ScoredChunk,
    TableRecord,
    Turn,
    VerifiedQuery,
)
from dbsay.observability.trace import Trace
from dbsay.writes.models import (
    TRANSITIONS,
    ApprovalKind,
    AuditEvent,
    WriteOutcome,
    WriteRequest,
    WriteState,
)
from sqlalchemy import Connection, Engine, Row, text
from sqlalchemy.exc import DBAPIError, IntegrityError, SQLAlchemyError

from dbsay_api.platform_db import tenant_transaction

EXPIRING = {WriteState.APPROVED, WriteState.EXECUTING}
AUDITED_FIELDS = {
    "connection_id", "requested_by", "approved_by", "approval_kind", "sql", "sql_hash",
    "ids_hash", "expires_at", "outcome",
}  # fmt: skip

INSERT_REQUEST = text(
    """
    insert into write_requests (id, tenant_id, connection_id, requested_by, approved_by,
      approval_kind, state, sql, sql_hash, preview, ids_hash, idempotency_key, expires_at,
      outcome, created_at, updated_at)
    values (:id, :tenant_id, :connection_id, :requested_by, :approved_by, :approval_kind, :state,
      :sql, :sql_hash, cast(:preview as jsonb), :ids_hash, :idempotency_key, :expires_at, null,
      :created_at, :updated_at)
    """
)
TRANSITION = text(
    """
    update write_requests
    set state = :to_state, updated_at = :now,
        approved_by = coalesce(cast(:approved_by as text), approved_by),
        approval_kind = coalesce(cast(:approval_kind as text), approval_kind),
        outcome = coalesce(cast(:outcome as jsonb), outcome)
    where id = :id and state = :from_state
      and (cast(:sql_hash as text) is null or sql_hash = :sql_hash)
      and (:expiry = 'any' or (:expiry = 'open' and expires_at > :now)
           or (:expiry = 'past' and expires_at <= :now))
    """
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def _vector_text(vector: Vectors) -> str:
    """pgvector's text form, so no client library is needed to send a vector."""
    return "[" + ",".join(repr(float(value)) for value in vector) + "]"


class PostgresStateStore:
    """A StateStore for one tenant. Thread-safe: each call takes its own pooled connection."""

    def __init__(
        self, engine: Engine, tenant_id: str, clock: Callable[[], datetime] = utc_now
    ) -> None:
        self._engine = engine
        self._tenant = tenant_id
        self._clock = clock

    def close(self) -> None:
        """The engine belongs to the caller, who may share it between tenants."""

    @contextmanager
    def _transaction(self) -> Iterator[Connection]:
        try:
            with tenant_transaction(self._engine, self._tenant) as connection:
                yield connection
        except (WriteConflict, StateStoreFailed):
            raise
        except SQLAlchemyError as error:
            # The type only: a driver message can quote the values of the failing row.
            cause = error.orig if isinstance(error, DBAPIError) else error
            raise StateStoreFailed(
                f"dbsay's state can't be read or written ({type(cause).__name__})"
            ) from error

    def _rows(self, query: str, values: dict[str, Any] | None = None) -> Sequence[Row[Any]]:
        with self._transaction() as connection:
            return connection.execute(text(query), values or {}).all()

    def _run(self, query: str, values: dict[str, Any] | list[dict[str, Any]]) -> int:
        with self._transaction() as connection:
            if isinstance(values, list) and not values:
                return 0
            return connection.execute(text(query), values).rowcount

    # Schema versions

    def create_version(self, connection_id: str) -> str:
        version_id = new_id()
        self._run(
            "insert into schema_versions (id, tenant_id, connection_id, status, created_at)"
            " values (:id, :tenant, :connection, 'building', :now)",
            {
                "id": version_id,
                "tenant": self._tenant,
                "connection": connection_id,
                "now": self._clock(),
            },
        )
        return version_id

    def activate(self, version_id: str) -> None:
        with self._transaction() as connection:
            found = connection.execute(
                text("select connection_id, seq from schema_versions where id = :id for update"),
                {"id": version_id},
            ).one_or_none()
            if found is None:
                raise StateStoreFailed("the schema version is gone; another run has replaced it")
            # Versions started after this one may still be building. They stay.
            connection.execute(
                text(
                    "delete from schema_versions where connection_id = :connection"
                    " and status <> 'active' and seq < :seq"
                ),
                {"connection": found.connection_id, "seq": found.seq},
            )
            connection.execute(
                text(
                    "update schema_versions set status = 'retired'"
                    " where connection_id = :connection and status = 'active'"
                ),
                {"connection": found.connection_id},
            )
            connection.execute(
                text(
                    "update schema_versions set status = 'active', activated_at = :now"
                    " where id = :id"
                ),
                {"id": version_id, "now": self._clock()},
            )

    def active_version(self, connection_id: str) -> str | None:
        rows = self._rows(
            "select id from schema_versions"
            " where connection_id = :connection and status = 'active'",
            {"connection": connection_id},
        )
        return str(rows[0].id) if rows else None

    def save_tables(self, version_id: str, tables: Iterable[TableRecord]) -> None:
        """Add or replace the records, all or none."""
        rows = [
            {
                "tenant": self._tenant,
                "version": version_id,
                "ref": str(table.ref),
                "digest": table.struct_hash,
                "record": table.model_dump_json(by_alias=True),
            }
            for table in tables
        ]
        self._run(
            "insert into db_tables (tenant_id, schema_version_id, ref, struct_hash, record)"
            " values (:tenant, :version, :ref, :digest, cast(:record as jsonb))"
            " on conflict (schema_version_id, ref)"
            " do update set struct_hash = excluded.struct_hash, record = excluded.record",
            rows,
        )

    def tables(self, version_id: str) -> list[TableRecord]:
        rows = self._rows(
            "select record::text as record from db_tables where schema_version_id = :version"
            " order by ref",
            {"version": version_id},
        )
        return [TableRecord.model_validate_json(row.record) for row in rows]

    def known_tables(self, connection_id: str) -> dict[tuple[str, str], TableRecord]:
        """Return the newest record for each table name and structural hash, from any version.

        Unfinished versions count, so a run that was stopped continues where it was.
        """
        rows = self._rows(
            "select t.ref, t.struct_hash, t.record::text as record from db_tables t"
            " join schema_versions v on v.id = t.schema_version_id"
            " where v.connection_id = :connection order by v.seq",
            {"connection": connection_id},
        )
        return {
            (row.ref, row.struct_hash): TableRecord.model_validate_json(row.record) for row in rows
        }

    def save_relationships(self, version_id: str, links: Iterable[Relationship]) -> None:
        rows = [
            {
                "tenant": self._tenant,
                "version": version_id,
                "record": link.model_dump_json(by_alias=True),
            }
            for link in links
        ]
        with self._transaction() as connection:
            connection.execute(
                text("delete from relationships where schema_version_id = :version"),
                {"version": version_id},
            )
            if rows:
                connection.execute(
                    text(
                        "insert into relationships (tenant_id, schema_version_id, record)"
                        " values (:tenant, :version, cast(:record as jsonb))"
                    ),
                    rows,
                )

    def relationships(self, version_id: str) -> list[Relationship]:
        rows = self._rows(
            "select record::text as record from relationships where schema_version_id = :version"
            " order by id",
            {"version": version_id},
        )
        return [Relationship.model_validate_json(row.record) for row in rows]

    # Chunks and vectors

    def known_vectors(self, texts: Sequence[str], model: str) -> dict[str, Vectors]:
        """Return the vectors of texts that were embedded with this model before."""
        if not texts:
            return {}
        rows = self._rows(
            "select distinct on (text) text, embedding::real[] as embedding from chunks"
            " where text = any(:texts) and model = :model",
            {"texts": list(texts), "model": model},
        )
        found = {row.text: np.array(row.embedding, dtype=np.float32) for row in rows}
        return {text: found[text] for text in texts if text in found}

    def save_chunks(
        self, version_id: str, chunks: Sequence[Chunk], vectors: Vectors, model: str
    ) -> None:
        """Add chunks, replacing those with the same id."""
        rows = [
            {
                "tenant": self._tenant,
                "version": version_id,
                "id": chunk.id,
                "kind": chunk.kind,
                "ref": chunk.ref,
                "text": chunk.text,
                "model": model,
                "embedding": _vector_text(vector),
            }
            for chunk, vector in zip(chunks, vectors, strict=True)
        ]
        self._run(
            "insert into chunks"
            " (tenant_id, schema_version_id, id, kind, ref, text, model, embedding)"
            " values (:tenant, :version, :id, :kind, :ref, :text, :model,"
            " cast(:embedding as vector))"
            " on conflict (schema_version_id, id) do update set kind = excluded.kind,"
            " ref = excluded.ref, text = excluded.text, model = excluded.model,"
            " embedding = excluded.embedding",
            rows,
        )

    def vector_search(
        self, version_id: str, query: Vectors, k: int, kinds: Iterable[str]
    ) -> list[ScoredChunk]:
        """Exact search by inner product, as the vectors are normalised (no ANN index, PRD 6)."""
        rows = self._rows(
            "select id, kind, ref, text, -(embedding <#> cast(:query as vector)) as score"
            " from chunks where schema_version_id = :version and kind = any(:kinds)"
            " order by embedding <#> cast(:query as vector), id limit :k",
            {
                "version": version_id,
                "query": _vector_text(query),
                "kinds": sorted(set(kinds)),
                "k": k,
            },
        )
        return [_scored(row) for row in rows]

    def keyword_search(
        self, version_id: str, query: str, k: int, kinds: Iterable[str]
    ) -> list[ScoredChunk]:
        """Find chunks with any of the words, best text-search rank first."""
        words = list(dict.fromkeys(re.findall(r"\w+", query.lower().replace("_", " "))))
        if not words:
            return []
        # Only \w characters reach the query, so |, &, ! or : in a question are never operators.
        terms = " | ".join(words)
        rows = self._rows(
            "select id, kind, ref, text, ts_rank(tsv, to_tsquery('simple', :terms)) as score"
            " from chunks where schema_version_id = :version and kind = any(:kinds)"
            " and tsv @@ to_tsquery('simple', :terms)"
            " order by score desc, id limit :k",
            {"version": version_id, "terms": terms, "kinds": sorted(set(kinds)), "k": k},
        )
        return [_scored(row) for row in rows]

    # Jobs

    def save_job(self, job: JobStatus) -> None:
        self._run(
            "insert into ingestion_jobs (id, tenant_id, connection_id, record, created_at)"
            " values (:id, :tenant, :connection, cast(:record as jsonb), :created)"
            " on conflict (tenant_id, id) do update set record = excluded.record",
            {
                "id": job.id,
                "tenant": self._tenant,
                "connection": job.connection_id,
                "record": job.model_dump_json(),
                "created": job.created_at,
            },
        )

    def job(self, job_id: str) -> JobStatus | None:
        rows = self._rows(
            "select record::text as record from ingestion_jobs where id = :id", {"id": job_id}
        )
        return JobStatus.model_validate_json(rows[0].record) if rows else None

    def latest_job(self, connection_id: str, kind: str) -> JobStatus | None:
        rows = self._rows(
            "select record::text as record from ingestion_jobs where connection_id = :connection"
            " and record->>'kind' = :kind order by created_at desc, id desc limit 1",
            {"connection": connection_id, "kind": kind},
        )
        return JobStatus.model_validate_json(rows[0].record) if rows else None

    # Business knowledge

    def glossary(self, connection_id: str) -> list[GlossaryTerm]:
        rows = self._rows(
            "select record::text as record from glossary_terms where connection_id = :connection"
            " order by name",
            {"connection": connection_id},
        )
        return [GlossaryTerm.model_validate_json(row.record) for row in rows]

    def save_term(self, connection_id: str, term: GlossaryTerm) -> None:
        self._run(
            "insert into glossary_terms (tenant_id, connection_id, name, record)"
            " values (:tenant, :connection, :name, cast(:record as jsonb))"
            " on conflict (tenant_id, connection_id, name) do update set record = excluded.record",
            {
                "tenant": self._tenant,
                "connection": connection_id,
                "name": term.term.casefold(),
                "record": term.model_dump_json(),
            },
        )

    def remove_term(self, connection_id: str, name: str) -> bool:
        return (
            self._run(
                "delete from glossary_terms where connection_id = :connection and name = :name",
                {"connection": connection_id, "name": name.casefold()},
            )
            > 0
        )

    def verified_queries(self, connection_id: str) -> list[VerifiedQuery]:
        rows = self._rows(
            "select record::text as record from verified_queries where connection_id = :connection"
            " order by id",
            {"connection": connection_id},
        )
        return [VerifiedQuery.model_validate_json(row.record) for row in rows]

    def save_verified_query(self, connection_id: str, query: VerifiedQuery) -> None:
        self._run(
            "insert into verified_queries (id, tenant_id, connection_id, record)"
            " values (:id, :tenant, :connection, cast(:record as jsonb))"
            " on conflict (tenant_id, connection_id, id) do update set record = excluded.record",
            {
                "id": query.id,
                "tenant": self._tenant,
                "connection": connection_id,
                "record": query.model_dump_json(by_alias=True),
            },
        )

    def remove_verified_query(self, connection_id: str, query_id: str) -> bool:
        return (
            self._run(
                "delete from verified_queries where connection_id = :connection and id = :id",
                {"connection": connection_id, "id": query_id},
            )
            > 0
        )

    # Writes

    def create_write(self, request: WriteRequest) -> None:
        row = request.model_dump(mode="json")
        row |= {
            "tenant_id": self._tenant,
            "preview": request.preview.model_dump_json(),
            "expires_at": request.expires_at,
            "created_at": request.created_at,
            "updated_at": request.updated_at,
        }
        row.pop("outcome", None)
        try:
            with self._transaction() as connection:
                connection.execute(INSERT_REQUEST, row)
                self._audit(connection, request.id, request.requested_by, request.state.value)
        except StateStoreFailed as error:
            if isinstance(error.__cause__, IntegrityError):
                raise WriteConflict(
                    "a write with this idempotency key was already proposed"
                ) from None
            raise

    def write(self, request_id: str) -> WriteRequest | None:
        with self._transaction() as connection:
            return self._read_write(connection, request_id)

    def transition_write(
        self,
        request_id: str,
        from_state: WriteState,
        to_state: WriteState,
        *,
        actor: str,
        sql_hash: str | None = None,
        approved_by: str | None = None,
        approval_kind: ApprovalKind | None = None,
        outcome: WriteOutcome | None = None,
    ) -> bool:
        if (from_state, to_state) not in TRANSITIONS:
            raise ValueError(f"a write can't go from {from_state} to {to_state}")
        expiry = "any"
        if to_state in EXPIRING and from_state != to_state:
            expiry = "open"
        elif to_state == WriteState.EXPIRED:
            expiry = "past"
        with self._transaction() as connection:
            changed = connection.execute(
                TRANSITION,
                {
                    "id": request_id,
                    "from_state": from_state.value,
                    "to_state": to_state.value,
                    "now": self._clock(),
                    "expiry": expiry,
                    "sql_hash": sql_hash,
                    "approved_by": approved_by,
                    "approval_kind": approval_kind,
                    "outcome": outcome.model_dump_json() if outcome is not None else None,
                },
            ).rowcount
            if changed:
                self._audit(connection, request_id, actor, to_state.value)
        return changed == 1

    def audit_events(self, request_id: str) -> list[AuditEvent]:
        rows = self._rows(
            "select at, actor, action, subject as request_id, details::text as details"
            " from audit_log where subject = :id order by id",
            {"id": request_id},
        )
        return [
            AuditEvent.model_validate({**row._asdict(), "details": json.loads(row.details)})
            for row in rows
        ]

    def _read_write(self, connection: Connection, request_id: str) -> WriteRequest | None:
        row = connection.execute(
            text(
                "select id, connection_id, requested_by, approved_by, approval_kind, state, sql,"
                " sql_hash, preview::text as preview, ids_hash, idempotency_key, expires_at,"
                " outcome::text as outcome, created_at, updated_at"
                " from write_requests where id = :id"
            ),
            {"id": request_id},
        ).one_or_none()
        if row is None:
            return None
        values = row._asdict()
        values["preview"] = json.loads(values["preview"])
        values["outcome"] = json.loads(values["outcome"]) if values["outcome"] else None
        return WriteRequest.model_validate(values)

    def _audit(self, connection: Connection, request_id: str, actor: str, action: str) -> None:
        """Record the request as it is now. Sample rows stay out: the request itself has them."""
        request = self._read_write(connection, request_id)
        assert request is not None  # noqa: S101 - written in the same transaction
        details = request.model_dump(mode="json", include=AUDITED_FIELDS)
        details["preview"] = request.preview.model_dump(mode="json", exclude={"sample_rows"})
        connection.execute(
            text(
                "insert into audit_log (tenant_id, at, actor, action, subject, details)"
                " values (:tenant, :at, :actor, :action, :subject, cast(:details as jsonb))"
            ),
            {
                "tenant": self._tenant,
                "at": self._clock(),
                "actor": actor,
                "action": action,
                "subject": request_id,
                "details": json.dumps(details),
            },
        )

    # Conversations and traces

    def save_turn(self, connection_id: str, conversation_id: str, turn: Turn) -> None:
        self._run(
            "insert into messages (tenant_id, connection_id, conversation_id, record)"
            " values (:tenant, :connection, :conversation, cast(:record as jsonb))",
            {
                "tenant": self._tenant,
                "connection": connection_id,
                "conversation": conversation_id,
                "record": turn.model_dump_json(),
            },
        )

    def turns(self, connection_id: str, conversation_id: str, limit: int) -> list[Turn]:
        rows = self._rows(
            "select record::text as record from messages where connection_id = :connection"
            " and conversation_id = :conversation order by id desc limit :limit",
            {"connection": connection_id, "conversation": conversation_id, "limit": limit},
        )
        return [Turn.model_validate_json(row.record) for row in reversed(rows)]

    def save_trace(self, trace: Trace) -> None:
        self._run(
            "insert into traces (id, tenant_id, connection_id, created_at, record)"
            " values (:id, :tenant, :connection, :created, cast(:record as jsonb))"
            " on conflict (tenant_id, id) do update set record = excluded.record",
            {
                "id": trace.id,
                "tenant": self._tenant,
                "connection": trace.connection_id,
                "created": trace.created_at,
                "record": trace.model_dump_json(),
            },
        )

    def trace(self, trace_id: str) -> Trace | None:
        rows = self._rows(
            "select record::text as record from traces where id = :id", {"id": trace_id}
        )
        return Trace.model_validate_json(rows[0].record) if rows else None

    def latest_traces(self, connection_id: str, limit: int) -> list[Trace]:
        rows = self._rows(
            "select record::text as record from traces where connection_id = :connection"
            " order by created_at desc, id desc limit :limit",
            {"connection": connection_id, "limit": limit},
        )
        return [Trace.model_validate_json(row.record) for row in rows]


def _scored(row: Row[Any]) -> ScoredChunk:
    chunk = Chunk(id=row.id, kind=row.kind, ref=row.ref, text=row.text)
    return ScoredChunk(chunk=chunk, score=float(row.score))
