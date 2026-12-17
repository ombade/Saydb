"""Write requests and their audit log in SQLite."""

import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from dbsay.errors import WriteConflict

from proto.writes.models import (
    TRANSITIONS,
    ApprovalKind,
    AuditEvent,
    WriteOutcome,
    WriteRequest,
    WriteState,
)

BUSY_TIMEOUT_S = 10
EXPIRING = {WriteState.APPROVED, WriteState.EXECUTING}

SCHEMA = """
create table if not exists write_requests (
  id text primary key,
  connection_id text not null,
  requested_by text not null,
  approved_by text,
  approval_kind text,
  state text not null,
  sql text not null,
  sql_hash text not null,
  preview text not null,
  ids_hash text not null,
  idempotency_key text not null unique,
  expires_at text not null,
  outcome text,
  created_at text not null,
  updated_at text not null
);
create table if not exists audit_log (
  id integer primary key autoincrement,
  at text not null,
  actor text not null,
  action text not null,
  request_id text not null,
  details text not null
);
create trigger if not exists audit_log_no_update before update on audit_log
begin select raise(abort, 'the audit log is append-only'); end;
create trigger if not exists audit_log_no_delete before delete on audit_log
begin select raise(abort, 'the audit log is append-only'); end;
"""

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


class SqliteWriteStore:
    """Every call opens its own connection, so threads and processes can share one file.

    Each change and its audit record are one SQLite transaction. sqlite3.Error is passed on.
    """

    def __init__(self, path: Path, clock: Callable[[], datetime] = utc_now) -> None:
        self._path = path
        self._clock = clock
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(mode=0o600)  # the SQL and the samples hold customer data
        with self._transaction() as database:
            for statement in SCHEMA.split(";\n"):
                # A trigger body holds a semicolon of its own, on the same line.
                if statement.strip():
                    database.execute(statement)

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        database = sqlite3.connect(self._path, timeout=BUSY_TIMEOUT_S, isolation_level=None)
        database.row_factory = sqlite3.Row
        try:
            database.execute("begin immediate")  # take the write lock before reading the clock
            yield database
            database.execute("commit")
        finally:
            database.close()  # rolls back if the commit wasn't reached

    def create(self, request: WriteRequest) -> None:
        """Store a new request. Raises WriteConflict if its idempotency key was used before."""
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

    def get(self, request_id: str) -> WriteRequest | None:
        with self._transaction() as database:
            return self._read(database, request_id)

    def transition(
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
        """Return what happened to a request, oldest first."""
        with self._transaction() as database:
            rows = database.execute(
                "select at, actor, action, request_id, details from audit_log"
                " where request_id = ? order by id",
                [request_id],
            ).fetchall()
        return [
            AuditEvent.model_validate({**dict(row), "details": json.loads(row["details"])})
            for row in rows
        ]

    def _read(self, database: sqlite3.Connection, request_id: str) -> WriteRequest | None:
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
        request = self._read(database, request_id)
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
