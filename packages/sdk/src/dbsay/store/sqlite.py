"""The state store in one SQLite file (LLD 14.1)."""

import json
import re
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock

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

BUSY_TIMEOUT_S = 10
EXPIRING = {WriteState.APPROVED, WriteState.EXECUTING}

# Script number n takes a file from version n to n + 1. Never change one that was released; add
# another. An existing file gets the scripts it hasn't had yet.
MIGRATIONS = (Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"),)

INSERT_REQUEST = """
insert into write_requests (id, connection_id, requested_by, approved_by, approval_kind, state,
  sql, sql_hash, preview, ids_hash, idempotency_key, expires_at, outcome, created_at, updated_at)
values (:id, :connection_id, :requested_by, :approved_by, :approval_kind, :state, :sql, :sql_hash,
  :preview, :ids_hash, :idempotency_key, :expires_at, :outcome, :created_at, :updated_at)
"""

TRANSITION = """
update write_requests
set state = :to_state, updated_at = :now,
    approved_by = coalesce(:approved_by, approved_by),
    approval_kind = coalesce(:approval_kind, approval_kind),
    outcome = coalesce(:outcome, outcome)
where id = :id and state = :from_state
  and (:sql_hash is null or sql_hash = :sql_hash)
  and (:expiry = 'any' or (:expiry = 'open' and expires_at > :now)
       or (:expiry = 'past' and expires_at <= :now))
"""


def utc_now() -> datetime:
    return datetime.now(UTC)


def _text(moment: datetime) -> str:
    """Always the same width and always UTC, so that comparing the text compares the times."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")


class SqliteStateStore:
    """One open connection behind a lock, so any thread may use it. Processes can share the file."""

    def __init__(
        self,
        path: Path | None,
        clock: Callable[[], datetime] = utc_now,
        migrations: Sequence[str] = MIGRATIONS,
    ) -> None:
        """`path` None keeps everything in memory, for tests."""
        self._clock = clock
        self._lock = RLock()
        self._matrices: dict[tuple[str, str], tuple[list[Chunk], Vectors]] = {}
        try:
            if path is not None:
                path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                path.touch(mode=0o600)  # write previews hold customer data
            self._database = sqlite3.connect(
                path or ":memory:",
                isolation_level=None,
                timeout=BUSY_TIMEOUT_S,
                check_same_thread=False,
            )
            self._database.row_factory = sqlite3.Row
            self._database.execute("pragma foreign_keys = on")
            if path is not None:
                # Readers in other processes go on while one writes.
                self._database.execute("pragma journal_mode = wal")
        except (OSError, sqlite3.Error) as error:
            raise StateStoreFailed(f"the state file {path} can't be opened: {error}") from error
        self._migrate(migrations)

    def close(self) -> None:
        with self._lock:
            self._database.close()

    def _migrate(self, migrations: Sequence[str]) -> None:
        with self._transaction() as database:
            (version,) = database.execute("pragma user_version").fetchone()
            if version > len(migrations):
                raise StateStoreFailed(
                    "the state file was written by a newer version of dbsay",
                    hint="Upgrade dbsay, or use another state_path.",
                )
            for script in migrations[version:]:
                for statement in _statements(script):
                    database.execute(statement)
            database.execute(f"pragma user_version = {len(migrations)}")

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        """Take the write lock first, so the clock is read after any wait."""
        with self._lock:
            try:
                self._database.execute("begin immediate")
                try:
                    yield self._database
                except BaseException:
                    self._database.execute("rollback")
                    raise
                self._database.execute("commit")
            except sqlite3.Error as error:
                raise StateStoreFailed(f"dbsay's state can't be written: {error}") from error

    def _rows(self, query: str, values: Sequence[object] = ()) -> list[sqlite3.Row]:
        with self._lock:
            try:
                return self._database.execute(query, values).fetchall()
            except sqlite3.Error as error:
                raise StateStoreFailed(f"dbsay's state can't be read: {error}") from error

    def _run(self, query: str, values: Sequence[object]) -> int:
        """Change rows and return how many."""
        with self._transaction() as database:
            return database.execute(query, values).rowcount

    # Schema versions

    def create_version(self, connection_id: str) -> str:
        version_id = new_id()
        self._run(
            "insert into schema_versions (id, connection_id, status, created_at)"
            " values (?, ?, 'building', ?)",
            [version_id, connection_id, _text(self._clock())],
        )
        return version_id

    def activate(self, version_id: str) -> None:
        with self._transaction() as database:
            found = database.execute(
                "select connection_id from schema_versions where id = ?", [version_id]
            ).fetchone()
            if found is None:
                raise StateStoreFailed("the schema version is gone; another run has replaced it")
            # Versions started after this one may still be building. They stay.
            database.execute(
                "delete from schema_versions where connection_id = ? and status <> 'active'"
                " and rowid < (select rowid from schema_versions where id = ?)",
                [found[0], version_id],
            )
            database.execute(
                "update schema_versions set status = 'retired'"
                " where connection_id = ? and status = 'active'",
                [found[0]],
            )
            database.execute(
                "update schema_versions set status = 'active' where id = ?", [version_id]
            )
        with self._lock:
            self._matrices.clear()

    def active_version(self, connection_id: str) -> str | None:
        rows = self._rows(
            "select id from schema_versions where connection_id = ? and status = 'active'",
            [connection_id],
        )
        return rows[0][0] if rows else None

    def save_tables(self, version_id: str, tables: Iterable[TableRecord]) -> None:
        """Add or replace the records, all or none."""
        rows = [
            (version_id, str(table.ref), table.struct_hash, table.model_dump_json(by_alias=True))
            for table in tables
        ]
        with self._transaction() as database:
            database.executemany(
                "insert or replace into tables (version_id, ref, struct_hash, record)"
                " values (?, ?, ?, ?)",
                rows,
            )

    def tables(self, version_id: str) -> list[TableRecord]:
        rows = self._rows(
            "select record from tables where version_id = ? order by ref", [version_id]
        )
        return [TableRecord.model_validate_json(record) for (record,) in rows]

    def known_tables(self, connection_id: str) -> dict[tuple[str, str], TableRecord]:
        """Return the newest record for each table name and structural hash, from any version.

        Unfinished versions count, so a run that was stopped continues where it was.
        """
        rows = self._rows(
            "select t.ref, t.struct_hash, t.record from tables t"
            " join schema_versions v on v.id = t.version_id"
            " where v.connection_id = ? order by v.rowid",
            [connection_id],
        )
        return {
            (ref, digest): TableRecord.model_validate_json(record) for ref, digest, record in rows
        }

    def save_relationships(self, version_id: str, links: Iterable[Relationship]) -> None:
        with self._transaction() as database:
            database.execute("delete from relationships where version_id = ?", [version_id])
            database.executemany(
                "insert into relationships (version_id, record) values (?, ?)",
                [(version_id, link.model_dump_json(by_alias=True)) for link in links],
            )

    def relationships(self, version_id: str) -> list[Relationship]:
        rows = self._rows("select record from relationships where version_id = ?", [version_id])
        return [Relationship.model_validate_json(record) for (record,) in rows]

    # Chunks and vectors

    def known_vectors(self, texts: Sequence[str], model: str) -> dict[str, Vectors]:
        """Return the vectors of texts that were embedded with this model before."""
        found = {}
        for text in texts:
            rows = self._rows(
                "select embedding from chunks where text = ? and model = ? limit 1", [text, model]
            )
            if rows:
                found[text] = np.frombuffer(rows[0][0], dtype=np.float32)
        return found

    def save_chunks(
        self, version_id: str, chunks: Sequence[Chunk], vectors: Vectors, model: str
    ) -> None:
        """Add chunks, replacing those with the same id."""
        rows = [
            (version_id, c.id, c.kind, c.ref, c.text, model, vector.astype(np.float32).tobytes())
            for c, vector in zip(chunks, vectors, strict=True)
        ]
        with self._transaction() as database:
            database.executemany(
                "delete from chunks where version_id = ? and id = ?", [row[:2] for row in rows]
            )
            database.executemany(
                "insert into chunks (version_id, id, kind, ref, text, model, embedding)"
                " values (?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        with self._lock:
            self._matrices.clear()

    def vector_search(
        self, version_id: str, query: Vectors, k: int, kinds: Iterable[str]
    ) -> list[ScoredChunk]:
        """Compare the query with every chunk. A few thousand rows take about a millisecond."""
        wanted = set(kinds)
        scored: list[ScoredChunk] = []
        for kind in sorted(wanted):
            chunks, matrix = self._matrix(version_id, kind)
            if chunks:
                scores = matrix @ query
                best = np.argsort(-scores, kind="stable")[:k]
                scored += [
                    ScoredChunk(chunk=chunks[index], score=float(scores[index])) for index in best
                ]
        return sorted(scored, key=lambda item: -item.score)[:k]

    def keyword_search(
        self, version_id: str, query: str, k: int, kinds: Iterable[str]
    ) -> list[ScoredChunk]:
        """Find chunks with any of the words, best BM25 score first."""
        words = list(dict.fromkeys(re.findall(r"\w+", query.lower().replace("_", " "))))
        wanted = json.dumps(sorted(set(kinds)))
        if not words:
            return []
        rows = self._rows(
            "select c.id, c.kind, c.ref, c.text, -bm25(chunks_fts) from chunks_fts"
            " join chunks c on c.row = chunks_fts.rowid"
            " where chunks_fts match ? and c.version_id = ?"
            " and c.kind in (select value from json_each(?))"
            " order by bm25(chunks_fts), c.id limit ?",
            # Each word is quoted, so AND, NEAR or * in a question are plain words.
            [" OR ".join(f'"{word}"' for word in words), version_id, wanted, k],
        )
        return [
            ScoredChunk(chunk=Chunk(id=id_, kind=kind, ref=ref, text=text), score=score)
            for id_, kind, ref, text, score in rows
        ]

    def _matrix(self, version_id: str, kind: str) -> tuple[list[Chunk], Vectors]:
        key = (version_id, kind)
        with self._lock:
            if key not in self._matrices:
                rows = self._rows(
                    "select id, kind, ref, text, embedding from chunks"
                    " where version_id = ? and kind = ? order by id",
                    [version_id, kind],
                )
                chunks = [
                    Chunk(id=row["id"], kind=row["kind"], ref=row["ref"], text=row["text"])
                    for row in rows
                ]
                vectors = [np.frombuffer(row["embedding"], dtype=np.float32) for row in rows]
                matrix = np.stack(vectors) if vectors else np.empty((0, 0), np.float32)
                self._matrices[key] = chunks, matrix
            return self._matrices[key]

    # Jobs

    def save_job(self, job: JobStatus) -> None:
        self._run(
            "insert or replace into jobs (id, connection_id, created_at, record)"
            " values (?, ?, ?, ?)",
            [job.id, job.connection_id, _text(job.created_at), job.model_dump_json()],
        )

    def job(self, job_id: str) -> JobStatus | None:
        rows = self._rows("select record from jobs where id = ?", [job_id])
        return JobStatus.model_validate_json(rows[0][0]) if rows else None

    def latest_job(self, connection_id: str, kind: str) -> JobStatus | None:
        rows = self._rows(
            "select record from jobs where connection_id = ?"
            " and json_extract(record, '$.kind') = ? order by created_at desc, id desc limit 1",
            [connection_id, kind],
        )
        return JobStatus.model_validate_json(rows[0][0]) if rows else None

    # Business knowledge

    def glossary(self, connection_id: str) -> list[GlossaryTerm]:
        rows = self._rows(
            "select record from glossary_terms where connection_id = ? order by name",
            [connection_id],
        )
        return [GlossaryTerm.model_validate_json(record) for (record,) in rows]

    def save_term(self, connection_id: str, term: GlossaryTerm) -> None:
        self._run(
            "insert or replace into glossary_terms (connection_id, name, record) values (?, ?, ?)",
            [connection_id, term.term.casefold(), term.model_dump_json()],
        )

    def remove_term(self, connection_id: str, name: str) -> bool:
        query = "delete from glossary_terms where connection_id = ? and name = ?"
        return self._run(query, [connection_id, name.casefold()]) > 0

    def verified_queries(self, connection_id: str) -> list[VerifiedQuery]:
        rows = self._rows(
            "select record from verified_queries where connection_id = ? order by id",
            [connection_id],
        )
        return [VerifiedQuery.model_validate_json(record) for (record,) in rows]

    def save_verified_query(self, connection_id: str, query: VerifiedQuery) -> None:
        self._run(
            "insert or replace into verified_queries (id, connection_id, record) values (?, ?, ?)",
            [query.id, connection_id, query.model_dump_json(by_alias=True)],
        )

    def remove_verified_query(self, connection_id: str, query_id: str) -> bool:
        query = "delete from verified_queries where connection_id = ? and id = ?"
        return self._run(query, [connection_id, query_id]) > 0

    # Writes

    def create_write(self, request: WriteRequest) -> None:
        row = request.model_dump(mode="json")
        row |= {
            "preview": request.preview.model_dump_json(),
            "outcome": None,
            "expires_at": _text(request.expires_at),
            "created_at": _text(request.created_at),
            "updated_at": _text(request.updated_at),
        }
        with self._transaction() as database:
            used = database.execute(
                "select 1 from write_requests where idempotency_key = ?", [request.idempotency_key]
            ).fetchone()
            if used is None:
                database.execute(INSERT_REQUEST, row)
                self._audit(database, request.id, request.requested_by, request.state.value)
        if used is not None:
            raise WriteConflict("a write with this idempotency key was already proposed")

    def write(self, request_id: str) -> WriteRequest | None:
        with self._transaction() as database:
            return self._read_write(database, request_id)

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
        with self._transaction() as database:
            changed = database.execute(
                TRANSITION,
                {
                    "id": request_id,
                    "from_state": from_state.value,
                    "to_state": to_state.value,
                    "now": _text(self._clock()),
                    "expiry": expiry,
                    "sql_hash": sql_hash,
                    "approved_by": approved_by,
                    "approval_kind": approval_kind,
                    "outcome": outcome.model_dump_json() if outcome is not None else None,
                },
            ).rowcount
            if changed:
                # A second record for `executing` is the one with the transaction id or the error.
                self._audit(database, request_id, actor, to_state.value)
        return changed == 1

    def audit_events(self, request_id: str) -> list[AuditEvent]:
        rows = self._rows(
            "select at, actor, action, request_id, details from audit_log"
            " where request_id = ? order by id",
            [request_id],
        )
        return [
            AuditEvent.model_validate({**dict(row), "details": json.loads(row["details"])})
            for row in rows
        ]

    def _read_write(self, database: sqlite3.Connection, request_id: str) -> WriteRequest | None:
        row = database.execute("select * from write_requests where id = ?", [request_id]).fetchone()
        if row is None:
            return None
        values = dict(row)
        values["preview"] = json.loads(values["preview"])
        values["outcome"] = json.loads(values["outcome"]) if values["outcome"] else None
        return WriteRequest.model_validate(values)

    def _audit(
        self, database: sqlite3.Connection, request_id: str, actor: str, action: str
    ) -> None:
        """Record the request as it is now. Sample rows stay out: the request itself has them."""
        request = self._read_write(database, request_id)
        assert request is not None  # noqa: S101 - written in the same transaction
        details = request.model_dump(
            mode="json",
            include={
                "connection_id", "requested_by", "approved_by", "approval_kind", "sql", "sql_hash",
                "ids_hash", "expires_at", "outcome",
            },
        )  # fmt: skip
        details["preview"] = request.preview.model_dump(mode="json", exclude={"sample_rows"})
        database.execute(
            "insert into audit_log (at, actor, action, request_id, details) values (?, ?, ?, ?, ?)",
            [_text(self._clock()), actor, action, request_id, json.dumps(details)],
        )

    # Conversations and traces

    def save_turn(self, connection_id: str, conversation_id: str, turn: Turn) -> None:
        self._run(
            "insert into turns (connection_id, conversation_id, record) values (?, ?, ?)",
            [connection_id, conversation_id, turn.model_dump_json()],
        )

    def turns(self, connection_id: str, conversation_id: str, limit: int) -> list[Turn]:
        rows = self._rows(
            "select record from turns where connection_id = ? and conversation_id = ?"
            " order by id desc limit ?",
            [connection_id, conversation_id, limit],
        )
        return [Turn.model_validate_json(record) for (record,) in reversed(rows)]

    def save_trace(self, trace: Trace) -> None:
        self._run(
            "insert or replace into traces (id, connection_id, created_at, record)"
            " values (?, ?, ?, ?)",
            [trace.id, trace.connection_id, _text(trace.created_at), trace.model_dump_json()],
        )

    def trace(self, trace_id: str) -> Trace | None:
        rows = self._rows("select record from traces where id = ?", [trace_id])
        return Trace.model_validate_json(rows[0][0]) if rows else None

    def latest_traces(self, connection_id: str, limit: int) -> list[Trace]:
        rows = self._rows(
            "select record from traces where connection_id = ?"
            " order by created_at desc, id desc limit ?",
            [connection_id, limit],
        )
        return [Trace.model_validate_json(record) for (record,) in rows]


def _statements(script: str) -> Iterator[str]:
    """Split a script. sqlite3's executescript() would commit the transaction around it."""
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            yield statement
            statement = ""
