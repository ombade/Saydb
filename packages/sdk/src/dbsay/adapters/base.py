"""What dbsay needs from a customer database (LLD 6.1)."""

from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any, Protocol

from dbsay.adapters.sql.privileges import PrivilegeReport
from dbsay.guard import GuardContext, GuardedQuery
from dbsay.ingestion.relationships import OverlapReader
from dbsay.ingestion.sampling import ValueReader
from dbsay.models import Dialect, RawTable
from dbsay.writes.models import WriteLimits, WritePreview


@dataclass(frozen=True)
class ReadLimits:
    statement_timeout_ms: int = 15_000
    row_cap: int = 1_000


@dataclass(frozen=True)
class ReadResult:
    columns: tuple[str, ...]
    rows: list[tuple[Any, ...]]
    truncated: bool
    elapsed_ms: float


@dataclass(frozen=True)
class ConnectionInfo:
    """`default_schema` is where unqualified names point: search_path, or the MySQL database."""

    dialect: Dialect
    server_version: str
    database: str
    user: str
    default_schema: str


@dataclass(frozen=True)
class ExplainResult:
    """The planner's view, with nothing run. `estimated_rows` is None if the plan doesn't say."""

    plan: str
    estimated_rows: int | None
    cost: float | None


class Source(Protocol):
    """One open connection for reading a schema. Reads use the read credential only."""

    def tables(self) -> Iterable[RawTable]: ...

    @property
    def values(self) -> ValueReader: ...

    @property
    def overlaps(self) -> OverlapReader: ...


class DatabaseAdapter(Protocol):
    """Every statement that runs here is a GuardedQuery, except the fixed catalog queries.

    No connection is kept between calls. Raises ConnectionFailed, EgressBlocked, QueryFailed
    and QueryTimeout, with scrubbed messages.
    """

    @property
    def dialect(self) -> Dialect: ...

    @property
    def writes_enabled(self) -> bool: ...

    def check_connection(self) -> ConnectionInfo: ...

    def check_privileges(self, schemas: list[str] | None = None) -> PrivilegeReport:
        """Whether the read credential can only read, and a fix script if not."""
        ...

    def source(self, schemas: list[str] | None = None) -> AbstractContextManager[Source]: ...

    def run_read(self, guarded: GuardedQuery, limits: ReadLimits | None = None) -> ReadResult:
        """Raises TypeError for anything that isn't a GuardedQuery read for this dialect."""
        ...

    def explain(self, guarded: GuardedQuery, limits: ReadLimits | None = None) -> ExplainResult:
        """Ask the planner about a read without running it."""
        ...

    def preview_write(
        self, guarded: GuardedQuery, context: GuardContext, limits: WriteLimits
    ) -> tuple[WritePreview, str]:
        """Return what the write would change and the hash of the affected keys (LLD 11.2)."""
        ...

    def run_write(
        self,
        guarded: GuardedQuery,
        context: GuardContext,
        *,
        expected_rows: int,
        expected_ids: str,
        limits: WriteLimits,
        before_commit: Callable[[str], None],
    ) -> str:
        """Run an approved write once, if it still affects the same rows (LLD 11.3).

        Returns the transaction id. Raises WritesDisabled without a write credential.
        """
        ...

    def close(self) -> None: ...
