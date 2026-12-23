"""Work that outlives one call, such as ingestion (LLD 6.5)."""

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Literal, Protocol

from dbsay.models import Frozen

JobState = Literal["queued", "running", "done", "failed", "cancelled"]


class JobStatus(Frozen):
    """How far a job is. `failed` counts parts that went wrong without stopping the job."""

    id: str
    connection_id: str
    kind: str
    state: JobState = "queued"
    done: int = 0
    total: int = 0
    failed: int = 0
    message: str = ""
    error: str | None = None  # scrubbed
    created_at: datetime
    updated_at: datetime

    @property
    def progress(self) -> float:
        """From 0 to 1."""
        if self.state == "done":
            return 1.0
        return self.done / self.total if self.total else 0.0

    @property
    def active(self) -> bool:
        return self.state in {"queued", "running"}


class JobControl(Protocol):
    """Given to a running job by whichever runner runs it."""

    def report(self, done: int, total: int, message: str = "", failed: int = 0) -> None:
        """Save progress where `status()` can read it."""
        ...

    def should_stop(self) -> bool:
        """True once someone asked the job to stop."""
        ...


class JobRunner(Protocol):
    def submit(self, kind: str, payload: Mapping[str, Any]) -> str:
        """Start the job and return its id. `payload` needs a `connection_id`."""
        ...

    def status(self, job_id: str) -> JobStatus:
        """Raises KeyError for an unknown id."""
        ...

    def cancel(self, job_id: str) -> None:
        """Ask the job to stop. It stops at its next step, and what it finished stays."""
        ...


class Cancelled(Exception):
    """Raised inside a job that was asked to stop."""
