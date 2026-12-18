"""Propose, approve, reject and execute writes (LLD section 11).

A request runs at most once. The step from approved to executing is a compare-and-set, and nothing
leads back. Three failures leave a request in `executing` for a person to look at: the process
died, the connection was lost during COMMIT, or the result couldn't be stored. WriteOutcome says
how to find out what happened.
"""

from collections.abc import Callable
from contextlib import closing
from datetime import datetime, timedelta
from uuid import uuid4

from dbsay.errors import (
    ApprovalExpired,
    DbSayError,
    GuardRejected,
    StateStoreFailed,
    WriteConflict,
    WriteOutcomeUnknown,
    WritesDisabled,
)
from dbsay.guard import GuardContext, GuardedQuery, check
from dbsay.guard.writes import parse_write
from dbsay.store.base import StateStore
from dbsay.store.sqlite import utc_now
from dbsay.writes.database import Connect, open_connection
from dbsay.writes.executor import run_write
from dbsay.writes.hashing import hash_sql
from dbsay.writes.models import WriteLimits, WriteOutcome, WriteRequest, WriteState
from dbsay.writes.preview import build_preview


class WriteFlow:
    """The write flow for one connection. `connect_write` is None if it has no write credential."""

    def __init__(
        self,
        store: StateStore,
        connection_id: str,
        connect_read: Connect,
        connect_write: Connect | None,
        limits: WriteLimits | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._store = store
        self._connection_id = connection_id
        self._connect_read = connect_read
        self._connect_write = connect_write
        self._limits = limits or WriteLimits()
        self._clock = clock

    def propose(
        self,
        guarded: GuardedQuery,
        context: GuardContext,
        requested_by: str,
        idempotency_key: str | None = None,
    ) -> WriteRequest:
        """Build the preview on the read credential and store the request.

        The approval deadline starts here, because the preview is what goes stale. Raises
        WritesDisabled, GuardRejected, WriteConflict for a used idempotency key, or the error of
        the preview query.
        """
        self._write_credential()
        if not isinstance(guarded, GuardedQuery) or guarded.kind != "write":
            raise TypeError("propose only accepts a GuardedQuery write")
        digest = hash_sql(guarded)
        if hash_sql(self._guard(guarded.sql, context)) != digest:
            raise GuardRejected("the statement can't be written out the same way twice")
        with closing(open_connection(self._connect_read)) as connection:
            preview, ids = build_preview(
                connection, parse_write(guarded, context), context, self._limits
            )
        now = self._clock()
        request = WriteRequest(
            id=str(uuid4()),
            connection_id=self._connection_id,
            requested_by=requested_by,
            sql=guarded.sql,
            sql_hash=digest,
            preview=preview,
            ids_hash=ids,
            idempotency_key=idempotency_key or str(uuid4()),
            expires_at=now + timedelta(seconds=self._limits.approval_ttl_s),
            created_at=now,
            updated_at=now,
        )
        self._store.create_write(request)
        return request

    def approve(self, request_id: str, approved_by: str, sql_hash: str) -> WriteRequest:
        """Approve the statement with this hash, which is the one the approver was shown.

        Approving twice changes nothing. Raises ApprovalExpired, or WriteConflict if the hash is
        for another statement or the request was rejected.
        """
        request = self._load(request_id)
        own = approved_by == request.requested_by
        if not self._store.transition_write(
            request_id,
            WriteState.PREVIEWED,
            WriteState.APPROVED,
            actor=approved_by,
            sql_hash=sql_hash,
            approved_by=approved_by,
            approval_kind="self_confirmation" if own else "second_person",
        ):
            request = self._after_refusal(request_id, approved_by)
            if request.state == WriteState.PREVIEWED:
                raise WriteConflict("the approval is for a different statement")
            if request.state == WriteState.REJECTED:
                raise WriteConflict("the write was rejected")
        return self._load(request_id)

    def reject(self, request_id: str, rejected_by: str) -> WriteRequest:
        """Reject a previewed request. Raises WriteConflict if it already got further."""
        self._store.transition_write(
            request_id, WriteState.PREVIEWED, WriteState.REJECTED, actor=rejected_by
        )
        request = self._load(request_id)
        if request.state not in {WriteState.REJECTED, WriteState.EXPIRED}:
            raise WriteConflict(f"the write can't be rejected any more, it is {request.state}")
        return request

    def execute(self, request_id: str, context: GuardContext, executed_by: str) -> WriteRequest:
        """Run an approved request, once.

        If it is running or has run before, return it as it is and do nothing. `context` is checked
        again, so a permission that was taken away after the approval counts. Raises
        ApprovalExpired, WriteConflict, QueryFailed and QueryTimeout with nothing changed, and
        WriteOutcomeUnknown if the write may have been saved.
        """
        connect_write = self._write_credential()
        request = self._load(request_id)
        if not self._store.transition_write(
            request_id, WriteState.APPROVED, WriteState.EXECUTING, actor=executed_by
        ):
            request = self._after_refusal(request_id, executed_by)
            if request.state in {WriteState.PREVIEWED, WriteState.REJECTED}:
                raise WriteConflict(f"the write was not approved, it is {request.state}")
            return request
        noted = WriteOutcome()

        def before_commit(transaction_id: str) -> None:
            nonlocal noted
            outcome = WriteOutcome(transaction_id=transaction_id)
            self._move(request_id, WriteState.EXECUTING, executed_by, outcome)
            noted = outcome  # only once it is stored, so the record never claims more

        try:
            guarded = self._approved_sql(request, context)
            run_write(
                open_connection(connect_write),
                guarded,
                parse_write(guarded, context),
                context,
                expected_rows=request.preview.affected_rows,
                expected_ids=request.ids_hash,
                limits=self._limits,
                before_commit=before_commit,
            )
        except DbSayError as error:
            unknown = isinstance(error, WriteOutcomeUnknown)
            state = WriteState.EXECUTING if unknown else WriteState.ROLLED_BACK
            details = {"error_code": error.code, "error": error.message}
            self._move(request_id, state, executed_by, noted.model_copy(update=details))
            raise
        done = noted.model_copy(update={"affected_rows": request.preview.affected_rows})
        try:
            self._move(request_id, WriteState.EXECUTED, executed_by, done)
        except (StateStoreFailed, WriteConflict) as error:
            raise WriteOutcomeUnknown(
                "the write was saved, but its result could not be recorded",
                hint="The request stays in `executing`. Don't propose the write again.",
            ) from error
        return self._load(request_id)

    def _write_credential(self) -> Connect:
        if self._connect_write is None:
            raise WritesDisabled(
                "writes are turned off, because this connection has no write credential",
                hint="Set a write DSN that uses its own database role.",
            )
        return self._connect_write

    def _guard(self, sql: str, context: GuardContext) -> GuardedQuery:
        decision = check(sql, context)
        if decision.guarded is None or decision.guarded.kind != "write":
            raise GuardRejected(f"the guard refused the write: {'; '.join(decision.reasons)}")
        return decision.guarded

    def _approved_sql(self, request: WriteRequest, context: GuardContext) -> GuardedQuery:
        """Return the stored SQL, if it is still what was approved and still allowed."""
        guarded = self._guard(request.sql, context)
        if hash_sql(guarded) != request.sql_hash:
            raise WriteConflict("the statement is not the one that was approved")
        return guarded

    def _move(
        self, request_id: str, to_state: WriteState, actor: str, outcome: WriteOutcome
    ) -> None:
        if not self._store.transition_write(
            request_id, WriteState.EXECUTING, to_state, actor=actor, outcome=outcome
        ):
            raise WriteConflict("the request was changed while the write was running")

    def _after_refusal(self, request_id: str, actor: str) -> WriteRequest:
        """Return the request after a refused step. Raise ApprovalExpired if it ran out of time."""
        for state in (WriteState.PREVIEWED, WriteState.APPROVED):
            self._store.transition_write(request_id, state, WriteState.EXPIRED, actor=actor)
        request = self._load(request_id)
        if request.state == WriteState.EXPIRED:
            raise ApprovalExpired("the approval window has passed", hint="Preview it again.")
        return request

    def _load(self, request_id: str) -> WriteRequest:
        request = self._store.write(request_id)
        if request is None or request.connection_id != self._connection_id:
            raise WriteConflict(f"there is no write request {request_id}")
        return request
