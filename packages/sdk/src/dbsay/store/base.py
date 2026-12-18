"""Where dbsay keeps what it knows (LLD 6.4). Never holds result rows, except write previews."""

from collections.abc import Iterable, Sequence
from typing import Protocol

from dbsay.embeddings.base import Vectors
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
    ApprovalKind,
    AuditEvent,
    WriteOutcome,
    WriteRequest,
    WriteState,
)


class StateStore(Protocol):
    """Safe to use from several threads. `connection_id` names a customer database.

    tests/contract/store_contract.py holds what every implementation must do. Any method raises
    StateStoreFailed if the state can't be read or written.
    """

    # Schema versions

    def create_version(self, connection_id: str) -> str:
        """Start a new version, which nothing uses until it is activated."""
        ...

    def activate(self, version_id: str) -> None:
        """Make a version the active one, in one step.

        The one before it stays until the next time, because a question may still be using it.
        Older ones of the same connection are removed, finished or not. Newer ones stay.
        """
        ...

    def active_version(self, connection_id: str) -> str | None: ...

    def save_tables(self, version_id: str, tables: Iterable[TableRecord]) -> None:
        """Add or replace the records, all or none."""
        ...

    def tables(self, version_id: str) -> list[TableRecord]:
        """Return the tables of a version, ordered by name."""
        ...

    def known_tables(self, connection_id: str) -> dict[tuple[str, str], TableRecord]:
        """Return the newest record for each table name and structural hash, from any version.

        Unfinished versions count, so a run that was stopped continues where it was.
        """
        ...

    def save_relationships(self, version_id: str, links: Iterable[Relationship]) -> None:
        """Replace the links of a version."""
        ...

    def relationships(self, version_id: str) -> list[Relationship]: ...

    # Chunks and vectors

    def known_vectors(self, texts: Sequence[str], model: str) -> dict[str, Vectors]:
        """Return the vectors of texts that were embedded with this model before."""
        ...

    def save_chunks(
        self, version_id: str, chunks: Sequence[Chunk], vectors: Vectors, model: str
    ) -> None:
        """Add chunks, replacing those with the same id."""
        ...

    def vector_search(
        self, version_id: str, query: Vectors, k: int, kinds: Iterable[str]
    ) -> list[ScoredChunk]:
        """Return the k chunks closest to the query, best first."""
        ...

    def keyword_search(
        self, version_id: str, query: str, k: int, kinds: Iterable[str]
    ) -> list[ScoredChunk]:
        """Find chunks with any of the words, best first."""
        ...

    # Jobs

    def save_job(self, job: JobStatus) -> None: ...

    def job(self, job_id: str) -> JobStatus | None: ...

    def latest_job(self, connection_id: str, kind: str) -> JobStatus | None: ...

    # Business knowledge

    def glossary(self, connection_id: str) -> list[GlossaryTerm]: ...

    def save_term(self, connection_id: str, term: GlossaryTerm) -> None:
        """Add a term, or replace the one with the same name in any case."""
        ...

    def remove_term(self, connection_id: str, name: str) -> bool:
        """Return whether there was one."""
        ...

    def verified_queries(self, connection_id: str) -> list[VerifiedQuery]: ...

    def save_verified_query(self, connection_id: str, query: VerifiedQuery) -> None: ...

    def remove_verified_query(self, connection_id: str, query_id: str) -> bool:
        """Return whether there was one."""
        ...

    # Writes. Each change and its audit record are stored together or not at all.

    def create_write(self, request: WriteRequest) -> None:
        """Store a new request. Raises WriteConflict if its idempotency key was used before."""
        ...

    def write(self, request_id: str) -> WriteRequest | None: ...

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
        """Move the request if it is still in `from_state`, and return whether it was.

        Approving and starting also need the request to be unexpired, and expiring needs it to be
        past its time. With `sql_hash`, the stored hash has to match too. Raises ValueError for a
        step the state machine doesn't have.
        """
        ...

    def audit_events(self, request_id: str) -> list[AuditEvent]:
        """Return what happened to a request, oldest first. Nothing can change these."""
        ...

    # Conversations and traces

    def save_turn(self, connection_id: str, conversation_id: str, turn: Turn) -> None: ...

    def turns(self, connection_id: str, conversation_id: str, limit: int) -> list[Turn]:
        """Return the last turns, oldest first."""
        ...

    def save_trace(self, trace: Trace) -> None: ...

    def trace(self, trace_id: str) -> Trace | None: ...

    def latest_traces(self, connection_id: str, limit: int) -> list[Trace]:
        """Return the newest first."""
        ...

    def close(self) -> None: ...
