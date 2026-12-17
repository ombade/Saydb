"""Hashing, the state machine and its store, and the parts of the flow that need no database."""

import itertools
import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from ipaddress import ip_address
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
import pytest
from dbsay.errors import (
    ApprovalExpired,
    ConnectionFailed,
    GuardRejected,
    QueryFailed,
    QueryTimeout,
    WriteConflict,
    WritesDisabled,
)
from dbsay.guard import GuardContext, GuardedQuery, check
from dbsay.models import TableRef
from dbsay.writes import SqliteWriteStore, WriteFlow, WritePreview, WriteRequest, WriteState
from dbsay.writes.database import open_connection, translate
from dbsay.writes.executor import run_write
from dbsay.writes.hashing import hash_ids, hash_sql
from dbsay.writes.models import TRANSITIONS, WriteLimits, WriteOutcome

pytestmark = pytest.mark.unit

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
PREVIEW = WritePreview(affected_rows=1, sample_rows=({"rental_id": 4},), cascades=(), triggers=())


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def store(tmp_path: Path, clock: Clock) -> SqliteWriteStore:
    return SqliteWriteStore(tmp_path / "state" / "writes.db", clock)


def make_request(**changes: Any) -> WriteRequest:
    values: dict[str, Any] = {
        "id": "w1",
        "connection_id": "pagila",
        "requested_by": "ana",
        "sql": "DELETE FROM rental WHERE rental_id = 4",
        "sql_hash": "hash",
        "preview": PREVIEW,
        "ids_hash": "ids",
        "idempotency_key": "key",
        "expires_at": NOW + timedelta(seconds=600),
        "created_at": NOW,
        "updated_at": NOW,
    }
    return WriteRequest(**{**values, **changes})


# ---- hashing


def test_ids_hash_ignores_the_order_of_rows_but_not_of_columns():
    assert hash_ids(["id"], [(1,), (2,), (10,)]) == hash_ids(["id"], [(10,), (1,), (2,)])
    assert hash_ids(["a", "b"], [(1, 2)]) != hash_ids(["a", "b"], [(2, 1)])
    assert hash_ids(["a", "b"], [(1, 2)]) != hash_ids(["b", "a"], [(1, 2)])


def test_different_keys_never_share_a_hash():
    key_sets: list[list[tuple[Any, ...]]] = [
        [],
        [(1,)],
        [("1",)],
        [(True,)],
        [(None,)],
        [("None",)],
        [(1.0,)],
        [(Decimal(1),)],
        [(Decimal("1.0"),)],
        [(b"1",)],
        [(1,), (1,)],
        [(1, 1)],
        [(12,)],
        [(1, 2)],
        [(1,), (2,)],
        [("a", "b")],
        [("a,b",)],
        [('a","b',)],
        [('a"],["str","b',)],
        [("a\x00b",)],
        [("a\x00", "b")],
        [("a", "\x00b")],
        [("a\\u0000b",)],
        [("a\nb",)],
        [("a",), ("b",)],
        [("a\n", "b")],
        [("",)],
        [("", "")],
        [("é",)],
        [("é",)],
        [(date(2026, 12, 16),)],
        [("2026-12-16",)],
        [(datetime(2026, 12, 16),)],
        [(NOW,)],
        [(time(12, 0),)],
        [(timedelta(days=1),)],
        [(timedelta(seconds=1),)],
        [(UUID(int=1),)],
        [(str(UUID(int=1)),)],
        [(ip_address("10.0.0.1"),)],
        [("10.0.0.1",)],
        [([1, 2],)],
        [([[1], 2],)],
        [(["1", "2"],)],
    ]
    hashes = [hash_ids(["id"], keys) for keys in key_sets]
    assert len(set(hashes)) == len(key_sets)


def test_the_time_zone_of_the_session_does_not_matter():
    elsewhere = NOW.astimezone(timezone(timedelta(hours=5, minutes=30)))
    assert hash_ids(["at"], [(NOW,)]) == hash_ids(["at"], [(elsewhere,)])


def test_unknown_key_types_are_refused():
    with pytest.raises(GuardRejected, match="type dict"):
        hash_ids(["id"], [({"a": 1},)])


def write(sql: str, schema: str = "sandbox") -> GuardedQuery:
    table = TableRef(schema=schema, name="rental")
    decision = check(sql, context(table))
    assert decision.guarded is not None, decision.reasons
    return decision.guarded


def context(table: TableRef) -> GuardContext:
    return GuardContext(
        tables={table: {"rental_id": "integer", "customer_id": "integer"}},
        primary_keys={table: ("rental_id",)},
        default_schema=table.schema_,
        mode="read_write",
    )


def test_sql_hash_covers_the_statement_and_where_its_names_point():
    base = hash_sql(write("delete from rental where rental_id = 4"))
    assert base == hash_sql(write("DELETE  FROM rental WHERE rental_id=4 -- four"))
    assert base != hash_sql(write("delete from rental where rental_id = 5"))
    assert base != hash_sql(write("delete from rental where rental_id = 4", schema="public"))


# ---- store and state machine


def test_request_survives_a_round_trip(store: SqliteWriteStore):
    request = make_request()
    store.create(request)
    assert store.get("w1") == request
    assert store.get("other") is None


def test_idempotency_key_is_unique(store: SqliteWriteStore):
    store.create(make_request())
    with pytest.raises(WriteConflict, match="idempotency key"):
        store.create(make_request(id="w2"))
    assert store.get("w2") is None


@pytest.mark.parametrize(("from_state", "to_state"), list(itertools.product(WriteState, repeat=2)))
def test_only_listed_transitions_exist(
    store: SqliteWriteStore, clock: Clock, from_state: WriteState, to_state: WriteState
):
    store.create(make_request(state=from_state))
    if to_state == WriteState.EXPIRED:
        clock.now = NOW + timedelta(hours=1)
    if (from_state, to_state) in TRANSITIONS:
        assert store.transition("w1", from_state, to_state, actor="ana")
        expected = to_state
    else:
        with pytest.raises(ValueError, match="can't go from"):
            store.transition("w1", from_state, to_state, actor="ana")
        expected = from_state
    request = store.get("w1")
    assert request is not None
    assert request.state == expected


def test_nothing_leaves_a_final_state_and_executing_never_goes_back():
    final = {
        WriteState.REJECTED,
        WriteState.EXPIRED,
        WriteState.EXECUTED,
        WriteState.ROLLED_BACK,
    }
    assert not [step for step in TRANSITIONS if step[0] in final]
    into_executing = {start for start, end in TRANSITIONS if end == WriteState.EXECUTING}
    assert into_executing == {WriteState.APPROVED, WriteState.EXECUTING}


def test_transition_from_the_wrong_state_changes_nothing(store: SqliteWriteStore):
    store.create(make_request())
    assert not store.transition("w1", WriteState.APPROVED, WriteState.EXECUTING, actor="ana")
    assert not store.transition("w2", WriteState.PREVIEWED, WriteState.APPROVED, actor="ana")
    assert store.get("w1") == make_request()
    assert [event.action for event in store.audit_events("w1")] == ["previewed"]


@pytest.mark.parametrize(("age", "open_"), [(599.999999, True), (600, False), (601, False)])
def test_the_deadline_is_exclusive(store: SqliteWriteStore, clock: Clock, age: float, open_: bool):
    store.create(make_request())
    clock.now = NOW + timedelta(seconds=age)
    expired = store.transition("w1", WriteState.PREVIEWED, WriteState.EXPIRED, actor="ana")
    assert expired is not open_
    approved = store.transition("w1", WriteState.PREVIEWED, WriteState.APPROVED, actor="ana")
    assert approved is open_


def test_deadline_is_compared_in_utc(tmp_path: Path):
    india = timezone(timedelta(hours=5, minutes=30))
    store = SqliteWriteStore(
        tmp_path / "w.db", lambda: (NOW + timedelta(minutes=5)).astimezone(india)
    )
    store.create(make_request())
    assert store.transition("w1", WriteState.PREVIEWED, WriteState.APPROVED, actor="ana")


def test_one_of_many_threads_wins(store: SqliteWriteStore, tmp_path: Path, clock: Clock):
    store.create(make_request(state=WriteState.APPROVED))

    def start(number: int) -> bool:
        own = SqliteWriteStore(tmp_path / "state" / "writes.db", clock)
        return own.transition(
            "w1", WriteState.APPROVED, WriteState.EXECUTING, actor=f"worker {number}"
        )

    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(start, range(8)))
    assert results.count(True) == 1
    assert len(store.audit_events("w1")) == 2


def test_audit_log_records_every_step_and_cannot_be_changed(
    store: SqliteWriteStore, tmp_path: Path
):
    store.create(make_request())
    store.transition(
        "w1", WriteState.PREVIEWED, WriteState.APPROVED, actor="ben", approved_by="ben"
    )
    first, second = store.audit_events("w1")
    assert (first.actor, first.action, second.actor, second.action) == (
        "ana",
        "previewed",
        "ben",
        "approved",
    )
    assert second.details["sql"] == "DELETE FROM rental WHERE rental_id = 4"
    assert second.details["approved_by"] == "ben"
    assert "sample_rows" not in second.details["preview"]
    with sqlite3.connect(tmp_path / "state" / "writes.db") as database:
        for sql in ("update audit_log set actor = 'x'", "delete from audit_log"):
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                database.execute(sql)


def test_state_file_is_private(store: SqliteWriteStore, tmp_path: Path):
    assert (tmp_path / "state" / "writes.db").stat().st_mode & 0o077 == 0


# ---- flow, as far as it goes without a database

RENTAL = TableRef(schema="sandbox", name="rental")


def no_database() -> psycopg.Connection:
    raise psycopg.OperationalError('connection failed: password for "10.1.2.3" is wrong')


@pytest.fixture
def flow(store: SqliteWriteStore, clock: Clock) -> WriteFlow:
    return WriteFlow(store, "pagila", no_database, no_database, clock=clock)


def test_writes_are_disabled_without_a_write_credential(store: SqliteWriteStore):
    store.create(make_request(state=WriteState.APPROVED))
    flow = WriteFlow(store, "pagila", no_database, None)
    with pytest.raises(WritesDisabled):
        flow.propose(write("delete from rental where true"), context(RENTAL), "ana")
    with pytest.raises(WritesDisabled):
        flow.execute("w1", context(RENTAL), "ana")
    assert len(store.audit_events("w1")) == 1


@pytest.mark.parametrize(
    ("approver", "kind"), [("ana", "self_confirmation"), ("ben", "second_person")]
)
def test_approval_records_who_and_how(
    store: SqliteWriteStore, flow: WriteFlow, approver: str, kind: str
):
    store.create(make_request())
    approved = flow.approve("w1", approver, "hash")
    assert approved.state == WriteState.APPROVED
    assert (approved.approved_by, approved.approval_kind) == (approver, kind)
    assert flow.approve("w1", "carl", "hash") == approved


def test_approval_is_for_one_statement(store: SqliteWriteStore, flow: WriteFlow):
    store.create(make_request())
    with pytest.raises(WriteConflict, match="different statement"):
        flow.approve("w1", "ana", "another hash")
    assert store.get("w1") == make_request()


def test_rejected_request_stays_rejected(store: SqliteWriteStore, flow: WriteFlow):
    store.create(make_request())
    assert flow.reject("w1", "ben").state == WriteState.REJECTED
    assert flow.reject("w1", "ben").state == WriteState.REJECTED
    with pytest.raises(WriteConflict, match="was rejected"):
        flow.approve("w1", "ana", "hash")
    with pytest.raises(WriteConflict, match="not approved"):
        flow.execute("w1", context(RENTAL), "ana")


def test_approved_request_cannot_be_rejected(store: SqliteWriteStore, flow: WriteFlow):
    store.create(make_request(state=WriteState.APPROVED))
    with pytest.raises(WriteConflict, match="it is approved"):
        flow.reject("w1", "ben")


@pytest.mark.parametrize("state", [WriteState.PREVIEWED, WriteState.APPROVED])
def test_late_approval_and_late_execution(
    store: SqliteWriteStore, flow: WriteFlow, clock: Clock, state: WriteState
):
    store.create(make_request(state=state))
    clock.now = NOW + timedelta(seconds=600)
    late: list[Callable[[], object]] = [
        lambda: flow.approve("w1", "ana", "hash"),
        lambda: flow.execute("w1", context(RENTAL), "ana"),
    ]
    for call in late:
        with pytest.raises(ApprovalExpired):
            call()
    request = store.get("w1")
    assert request is not None
    assert request.state == WriteState.EXPIRED


def test_requests_of_another_connection_are_out_of_reach(store: SqliteWriteStore, clock: Clock):
    store.create(make_request(state=WriteState.APPROVED))
    other = WriteFlow(store, "scale", no_database, no_database, clock=clock)
    with pytest.raises(WriteConflict, match="no write request"):
        other.execute("w1", context(RENTAL), "ana")
    assert store.get("w1") == make_request(state=WriteState.APPROVED)


def test_failed_connection_is_a_rollback_with_a_scrubbed_error(
    store: SqliteWriteStore, flow: WriteFlow
):
    guarded = write("delete from rental where rental_id = 4")
    store.create(
        make_request(state=WriteState.APPROVED, sql=guarded.sql, sql_hash=hash_sql(guarded))
    )
    with pytest.raises(ConnectionFailed) as caught:
        flow.execute("w1", context(RENTAL), "ana")
    assert "10.1.2.3" not in caught.value.message
    assert caught.value.__context__ is None
    request = store.get("w1")
    assert request is not None
    assert request.state == WriteState.ROLLED_BACK
    assert request.outcome == WriteOutcome(
        error_code="connection_failed", error=caught.value.message
    )


def test_a_permission_taken_away_after_the_approval_counts(
    store: SqliteWriteStore, flow: WriteFlow
):
    guarded = write("delete from rental where rental_id = 4")
    store.create(
        make_request(state=WriteState.APPROVED, sql=guarded.sql, sql_hash=hash_sql(guarded))
    )
    read_only = GuardContext(tables=context(RENTAL).tables, default_schema="sandbox")
    with pytest.raises(GuardRejected, match="DELETE statements are not allowed"):
        flow.execute("w1", read_only, "ana")


def test_only_guarded_writes_are_accepted(flow: WriteFlow):
    read = check("select 1", context(RENTAL)).guarded
    for wrong in ("delete from rental where true", read):
        with pytest.raises(TypeError, match="GuardedQuery write"):
            flow.propose(wrong, context(RENTAL), "ana")  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="GuardedQuery write"):
            run_write(
                None,  # type: ignore[arg-type]
                wrong,  # type: ignore[arg-type]
                None,  # type: ignore[arg-type]
                context(RENTAL),
                expected_rows=1,
                expected_ids="",
                limits=WriteLimits(),
                before_commit=lambda _: None,
            )


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (psycopg.errors.QueryCanceled(), QueryTimeout),
        (psycopg.errors.LockNotAvailable(), QueryTimeout),
        (psycopg.errors.SerializationFailure(), WriteConflict),
        (psycopg.errors.DeadlockDetected(), WriteConflict),
        (psycopg.errors.ForeignKeyViolation("value 'mary'"), QueryFailed),
    ],
)
def test_database_errors_are_translated(error: psycopg.Error, expected: type[Exception]):
    translated = translate(error, WriteLimits())
    assert type(translated) is expected
    assert "mary" not in translated.message


def test_open_connection_passes_the_connection_on():
    connection = object()
    assert open_connection(lambda: connection) is connection  # type: ignore[arg-type, return-value]
