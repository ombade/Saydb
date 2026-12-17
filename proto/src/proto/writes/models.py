"""Write requests and the states they go through (LLD 11.1)."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

ApprovalKind = Literal["self_confirmation", "second_person"]


class WriteState(StrEnum):
    PREVIEWED = "previewed"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    EXECUTING = "executing"
    EXECUTED = "executed"
    ROLLED_BACK = "rolled_back"


# Nothing leads out of `executing` back to `approved`. If the process dies around COMMIT, the
# request stays in `executing` until a person has checked what happened, so it can't run twice.
# executing -> executing only adds the transaction id or the reason the outcome is unknown.
TRANSITIONS = frozenset(
    {
        (WriteState.PREVIEWED, WriteState.APPROVED),
        (WriteState.PREVIEWED, WriteState.REJECTED),
        (WriteState.PREVIEWED, WriteState.EXPIRED),
        (WriteState.APPROVED, WriteState.EXPIRED),
        (WriteState.APPROVED, WriteState.EXECUTING),
        (WriteState.EXECUTING, WriteState.EXECUTING),
        (WriteState.EXECUTING, WriteState.EXECUTED),
        (WriteState.EXECUTING, WriteState.ROLLED_BACK),
    }
)


@dataclass(frozen=True)
class WriteLimits:
    statement_timeout_ms: int = 15_000
    lock_timeout_ms: int = 3_000
    approval_ttl_s: int = 600
    max_rows: int = 10_000
    sample_rows: int = 20


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class WritePreview(Frozen):
    """What the approver sees. Sample rows are for people and never go to a model.

    A sample value is the value itself, or {"before": ..., "after": ...} for a column an update
    changes. Personal values are masked.
    """

    affected_rows: int
    sample_rows: tuple[dict[str, Any], ...]
    cascades: tuple[str, ...]
    triggers: tuple[str, ...]


class WriteOutcome(Frozen):
    """How the execution ended, or how far it got.

    `transaction_id` is stored before COMMIT. For a request stuck in `executing`,
    `select txid_status(<transaction_id>)` on the database says whether it was committed. With no
    transaction id it never reached COMMIT.
    """

    affected_rows: int | None = None
    transaction_id: str | None = None
    error_code: str | None = None
    error: str | None = None  # scrubbed


class WriteRequest(Frozen):
    id: str
    connection_id: str
    requested_by: str
    approved_by: str | None = None
    approval_kind: ApprovalKind | None = None
    state: WriteState = WriteState.PREVIEWED
    sql: str
    sql_hash: str
    preview: WritePreview
    ids_hash: str
    idempotency_key: str
    expires_at: datetime
    outcome: WriteOutcome | None = None
    created_at: datetime
    updated_at: datetime


class AuditEvent(Frozen):
    at: datetime
    actor: str
    action: str
    request_id: str
    details: dict[str, Any]
