"""The write flow against a real replica set.

Everything runs in a throwaway database with users of its own, because dbsay_write may only touch
the sandbox, which other tests read.
"""

import json
import secrets
import threading
import traceback
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from bson import Decimal128, ObjectId
from dbsay.adapters.mongodb import writes as writes_module
from dbsay.adapters.mongodb.adapter import MongoDBAdapter
from dbsay.errors import (
    GuardRejected,
    QueryFailed,
    QueryTimeout,
    StateStoreFailed,
    WriteConflict,
    WriteOutcomeUnknown,
)
from dbsay.evals.local import load_settings
from dbsay.guard import GuardContext, GuardedQuery, check
from dbsay.store.sqlite import SqliteStateStore
from dbsay.writes.flow import WriteFlow
from dbsay.writes.models import WriteLimits, WriteRequest, WriteState
from pymongo import MongoClient
from pymongo.errors import AutoReconnect
from pymongo.synchronous.client_session import ClientSession

pytestmark = pytest.mark.integration

Client = MongoClient[dict[str, Any]]
IDS = [ObjectId(f"65a00000000000000000000{n}") for n in range(5)]
CUSTOMERS = [
    {"_id": 1, "name": {"first": "Mary"}, "email": "mary@example.org", "city": "Pune", "points": 5},
    {"_id": 2, "name": {"first": "Ravi"}, "email": "ravi@example.org", "city": "Pune", "points": 0},
    {"_id": 3, "name": {"first": "Li"}, "email": "li@example.org", "city": "Oslo", "points": 9},
]
ORDERS: list[dict[str, Any]] = [
    {
        "_id": IDS[n],
        "number": n,
        "status": status,
        "total": Decimal128(f"{n}.50"),
        "placed_at": datetime(2026, 1, n, tzinfo=UTC),
        "items": [{"sku": "a", "quantity": n}],
        "shipping": {"carrier": "DHL"},
    }
    for n, status in ((1, "pending"), (2, "paid"), (3, "pending"), (4, "paid"))
]
PENDING = {"status": "pending"}


class Shop:
    """`admin` works outside the write flow. The adapter gets the two limited users."""

    def __init__(self) -> None:
        self.settings = load_settings()
        self.name = f"dbsay_writes_test_{secrets.token_hex(6)}"
        self.passwords = {"read": secrets.token_hex(8), "write": secrets.token_hex(8)}
        self.admin = self.client("admin", self.settings.passwords["admin"])

    def client(self, user: str, password: str) -> Client:
        return MongoClient(
            f"mongodb://127.0.0.1:{self.settings.ports['mongo']}/?directConnection=true",
            username=user,
            password=password,
            tz_aware=True,
            retryWrites=False,
            uuidRepresentation="standard",
        )

    def connect(self, use: str) -> Client:
        return self.client(f"{self.name}_{use}", self.passwords[use])

    def create(self) -> None:
        actions = ["find", "insert", "update", "remove"]
        resource = {"db": self.name, "collection": ""}
        self.admin.admin.command(
            "createRole",
            f"{self.name}_writer",
            privileges=[{"resource": resource, "actions": actions}],
            roles=[],
        )
        roles = {"read": {"role": "read", "db": self.name}, "write": f"{self.name}_writer"}
        for use, role in roles.items():
            user = f"{self.name}_{use}"
            self.admin.admin.command("createUser", user, pwd=self.passwords[use], roles=[role])

    def drop(self) -> None:
        self.admin.drop_database(self.name)
        for use in self.passwords:
            self.admin.admin.command("dropUser", f"{self.name}_{use}")
        self.admin.admin.command("dropRole", f"{self.name}_writer")
        self.admin.close()

    def fill(self) -> None:
        database = self.admin[self.name]
        for name, documents in (("customers", CUSTOMERS), ("orders", ORDERS)):
            database[name].delete_many({})
            database[name].insert_many(documents)

    def __getitem__(self, name: str) -> Any:
        return self.admin[self.name][name]

    def contents(self) -> dict[str, list[dict[str, Any]]]:
        return {name: list(self[name].find().sort("_id")) for name in ("customers", "orders")}

    def adapter(self) -> MongoDBAdapter:
        return MongoDBAdapter(
            self.name, lambda: self.connect("read"), lambda: self.connect("write")
        )

    def context(self) -> GuardContext:
        with self.adapter().source() as source:
            tables = list(source.tables())
        return GuardContext(
            tables={t.ref: {c.name: c.data_type for c in t.columns} for t in tables},
            primary_keys={t.ref: t.primary_key for t in tables},
            mode="read_write",
            default_schema=self.name,
            dialect="mongodb",
        )


@pytest.fixture(scope="module")
def server() -> Iterator[Shop]:
    shop = Shop()
    shop.create()
    try:
        shop.fill()
        yield shop
    finally:
        shop.drop()


@pytest.fixture
def shop(server: Shop) -> Shop:
    server.fill()
    return server


@pytest.fixture
def store(tmp_path: Path) -> SqliteStateStore:
    return SqliteStateStore(tmp_path / "writes.db")


@pytest.fixture
def flow(shop: Shop, store: SqliteStateStore) -> WriteFlow:
    return WriteFlow(store, "shop", shop.adapter())


def guarded(collection: str, context: GuardContext, **change: Any) -> GuardedQuery:
    decision = check(json.dumps({"collection": collection, **change}), context)
    assert decision.guarded is not None, decision.reasons
    return decision.guarded


def set_status(status: str, chosen: dict[str, Any] = PENDING) -> dict[str, Any]:
    return {"update_many": {"filter": chosen, "update": {"$set": {"status": status}}}}


def approved(flow: WriteFlow, shop: Shop, collection: str, **change: Any) -> WriteRequest:
    context = shop.context()
    request = flow.propose(guarded(collection, context, **change), context, "ana")
    return flow.approve(request.id, "ana", request.sql_hash)


def stored(store: SqliteStateStore, request: WriteRequest) -> WriteRequest:
    current = store.write(request.id)
    assert current is not None
    return current


def committed(shop: Shop, session_id: str | None) -> bool:
    """What LLD 22.5 tells a person to do with a request that is stuck in `executing`."""
    assert session_id is not None
    found = shop.admin.config.transactions.find_one({"_id.id": UUID(session_id)})
    return found is not None and found["state"] == "committed"


# ---- preview


def test_update_preview_shows_old_and_new_values_and_changes_nothing(shop: Shop, flow: WriteFlow):
    before = shop.contents()
    context = shop.context()
    change = {
        "filter": {"city": "Pune"},
        "update": {
            "$set": {"email": "new@example.org", "city": "Delhi"},
            "$inc": {"points": 10},
            "$unset": {"name": ""},
        },
    }
    request = flow.propose(guarded("customers", context, update_many=change), context, "ana")
    assert request.state == WriteState.PREVIEWED
    assert request.preview.affected_rows == 2
    assert request.preview.sample_rows[0] == {
        "_id": 1,
        "email": {"before": "<masked>", "after": "<masked>"},
        "city": {"before": "Pune", "after": "Delhi"},
        "points": {"before": 5, "after": 15},
        "name": {"before": "<masked>", "after": None},
    }
    assert shop.contents() == before


def test_delete_preview_shows_documents_without_personal_values(shop: Shop, flow: WriteFlow):
    context = shop.context()
    customer = guarded("customers", context, delete_many={"filter": {"_id": 1}})
    assert flow.propose(customer, context, "ana").preview.sample_rows == (
        {
            "_id": 1,
            "name.first": "<masked>",
            "email": "<masked>",
            "city": "Pune",
            "points": 5,
        },
    )
    order = guarded("orders", context, delete_many={"filter": {"number": 1}})
    row = flow.propose(order, context, "ana").preview.sample_rows[0]
    assert (row["_id"], row["items"], row["shipping.carrier"]) == (
        str(IDS[1]),
        "<1 elements>",
        "DHL",
    )


def test_too_many_documents_are_refused(shop: Shop, store: SqliteStateStore):
    context = shop.context()
    change = guarded("orders", context, delete_many={"filter": {"number": {"$gte": 1}}})
    few = WriteFlow(store, "shop", shop.adapter(), WriteLimits(sample_rows=1, max_rows=4))
    preview = few.propose(change, context, "ana").preview
    assert (preview.affected_rows, len(preview.sample_rows)) == (4, 1)
    fewer = WriteFlow(store, "shop", shop.adapter(), WriteLimits(max_rows=3))
    with pytest.raises(GuardRejected, match="more than 3 documents"):
        fewer.propose(change, context, "ana")


# ---- execution


def test_approved_update_runs_once_and_is_audited(
    shop: Shop, flow: WriteFlow, store: SqliteStateStore
):
    request = approved(flow, shop, "orders", **set_status("cancelled"))
    done = flow.execute(request.id, shop.context(), "ana")
    assert done.state == WriteState.EXECUTED
    assert done.outcome is not None
    assert done.outcome.affected_rows == 2
    assert [order["status"] for order in shop.contents()["orders"]] == [
        "cancelled",
        "paid",
        "cancelled",
        "paid",
    ]
    assert committed(shop, done.outcome.transaction_id)
    assert [event.action for event in store.audit_events(request.id)] == [
        "previewed",
        "approved",
        "executing",
        "executing",  # with the session id, before the commit
        "executed",
    ]


def test_delete_and_insert(shop: Shop, flow: WriteFlow):
    request = approved(flow, shop, "orders", delete_many={"filter": PENDING})
    assert flow.execute(request.id, shop.context(), "ana").state == WriteState.EXECUTED
    assert [order["number"] for order in shop.contents()["orders"]] == [2, 4]

    new = {
        "number": 9,
        "status": "paid",
        "total": {"$numberDecimal": "12.30"},
        "placed_at": {"$date": "2026-03-01T00:00:00Z"},
        "items": [{"sku": "b", "quantity": 1}],
    }
    request = approved(flow, shop, "orders", insert_many={"documents": [new]})
    assert request.preview.affected_rows == 1
    assert request.preview.sample_rows[0]["total"] == "12.30"
    assert flow.execute(request.id, shop.context(), "ana").state == WriteState.EXECUTED
    added = shop["orders"].find_one({"number": 9})
    assert added["total"] == Decimal128("12.30")
    assert added["placed_at"] == datetime(2026, 3, 1, tzinfo=UTC)
    assert isinstance(added["_id"], ObjectId)


def test_calculated_values_match_the_preview(shop: Shop, flow: WriteFlow):
    update = {
        "$mul": {"total": {"$numberDecimal": "1.10"}},
        "$inc": {"number": 100},
        "$set": {"shipping.carrier": "$status"},
    }
    change = {"filter": PENDING, "update": update}
    request = approved(flow, shop, "orders", update_many=change)
    flow.execute(request.id, shop.context(), "ana")
    sample = request.preview.sample_rows[0]
    order = shop["orders"].find_one({"_id": IDS[1]})
    assert str(order["total"]) == sample["total"]["after"]
    assert order["number"] == sample["number"]["after"] == 101
    assert order["shipping"]["carrier"] == sample["shipping.carrier"]["after"] == "$status"


def test_a_document_that_already_has_the_new_value_counts(shop: Shop, flow: WriteFlow):
    request = approved(flow, shop, "orders", **set_status("paid", {"number": {"$lte": 2}}))
    assert request.preview.affected_rows == 2
    assert flow.execute(request.id, shop.context(), "ana").state == WriteState.EXECUTED


# ---- documents that changed


def one_leaves(shop: Shop) -> None:
    shop["orders"].update_one({"number": 1}, {"$set": {"status": "paid"}})


def one_joins(shop: Shop) -> None:
    shop["orders"].update_one({"number": 2}, {"$set": {"status": "pending"}})


def one_for_another(shop: Shop) -> None:
    one_leaves(shop)
    one_joins(shop)


def one_is_deleted(shop: Shop) -> None:
    shop["orders"].delete_one({"number": 1})


def one_gets_another_id(shop: Shop) -> None:
    """The same content, and the same id to look at, but as text."""
    order = shop["orders"].find_one_and_delete({"number": 1})
    shop["orders"].insert_one({**order, "_id": str(order["_id"])})


@pytest.mark.parametrize(
    "interfere", [one_leaves, one_joins, one_for_another, one_is_deleted, one_gets_another_id]
)
def test_race_documents_changed_since_the_preview(
    shop: Shop, flow: WriteFlow, store: SqliteStateStore, interfere: Callable[[Shop], None]
):
    request = approved(flow, shop, "orders", delete_many={"filter": PENDING})
    context = shop.context()
    interfere(shop)
    before = shop.contents()
    with pytest.raises(WriteConflict, match="changed since the preview"):
        flow.execute(request.id, context, "ana")
    assert shop.contents() == before
    current = stored(store, request)
    assert current.state == WriteState.ROLLED_BACK
    assert current.outcome is not None
    assert current.outcome.error_code == "write_conflict"


def between_comparison_and_write(
    monkeypatch: pytest.MonkeyPatch, interfere: Callable[[], object]
) -> None:
    real = writes_module._apply

    def interfere_then_apply(*arguments: Any) -> int:
        interfere()
        return real(*arguments)

    monkeypatch.setattr(writes_module, "_apply", interfere_then_apply)


def test_race_an_approved_document_changes_after_the_comparison(
    shop: Shop, flow: WriteFlow, store: SqliteStateStore, monkeypatch: pytest.MonkeyPatch
):
    request = approved(flow, shop, "orders", **set_status("cancelled"))
    between_comparison_and_write(monkeypatch, lambda: one_leaves(shop))
    with pytest.raises(WriteConflict, match="another session") as caught:
        flow.execute(request.id, shop.context(), "ana")
    assert caught.value.__context__ is None
    assert [order["status"] for order in shop.contents()["orders"]] == [
        "paid",  # the other session's change
        "paid",
        "pending",
        "paid",
    ]
    assert stored(store, request).state == WriteState.ROLLED_BACK


def test_race_another_document_joins_after_the_comparison(
    shop: Shop, flow: WriteFlow, monkeypatch: pytest.MonkeyPatch
):
    request = approved(flow, shop, "orders", delete_many={"filter": PENDING})
    between_comparison_and_write(monkeypatch, lambda: one_joins(shop))
    assert flow.execute(request.id, shop.context(), "ana").state == WriteState.EXECUTED
    # Order 2 is pending now, but nobody approved deleting it.
    assert [(o["number"], o["status"]) for o in shop.contents()["orders"]] == [
        (2, "pending"),
        (4, "paid"),
    ]


def test_a_document_held_by_another_transaction(shop: Shop, flow: WriteFlow):
    request = approved(flow, shop, "orders", **set_status("cancelled"))
    context = shop.context()
    with shop.admin.start_session() as other:
        other.start_transaction()
        shop["orders"].update_one({"number": 1}, {"$set": {"number": 11}}, session=other)
        with pytest.raises(WriteConflict, match="another session"):
            flow.execute(request.id, context, "ana")
        other.commit_transaction()
    assert [order["status"] for order in shop.contents()["orders"]].count("cancelled") == 0


# ---- running twice


def test_second_execute_returns_the_result_of_the_first(shop: Shop, flow: WriteFlow):
    more = {"filter": {"_id": 1}, "update": {"$inc": {"points": 1}}}
    request = approved(flow, shop, "customers", update_many=more)
    first = flow.execute(request.id, shop.context(), "ana")
    assert flow.execute(request.id, shop.context(), "ana") == first
    assert shop["customers"].find_one({"_id": 1})["points"] == 6


def test_six_threads_execute_at_once(shop: Shop, flow: WriteFlow, store: SqliteStateStore):
    more = {"filter": {"_id": 1}, "update": {"$inc": {"points": 1}}}
    request = approved(flow, shop, "customers", update_many=more)
    context = shop.context()
    barrier = threading.Barrier(6)

    def execute(_: int) -> WriteState:
        own = WriteFlow(store, "shop", shop.adapter())
        barrier.wait()
        return own.execute(request.id, context, "ana").state

    with ThreadPoolExecutor(6) as pool:
        states = list(pool.map(execute, range(6)))
    assert set(states) <= {WriteState.EXECUTING, WriteState.EXECUTED}
    assert WriteState.EXECUTED in states
    assert shop["customers"].find_one({"_id": 1})["points"] == 6
    actions = [event.action for event in store.audit_events(request.id)]
    assert actions.count("executed") == 1


# ---- errors and lost connections


def test_duplicate_id_undoes_the_whole_insert(shop: Shop, flow: WriteFlow, store: SqliteStateStore):
    documents = [{"_id": 8, "city": "Rome"}, {"_id": 3, "city": "Bonn"}]
    request = approved(flow, shop, "customers", insert_many={"documents": documents})
    before = shop.contents()
    with pytest.raises(QueryFailed, match="DuplicateKey") as caught:
        flow.execute(request.id, shop.context(), "ana")
    assert "Bonn" not in "".join(traceback.format_exception(caught.value))
    assert shop.contents() == before
    assert stored(store, request).state == WriteState.ROLLED_BACK


def test_a_validator_refuses_the_change(shop: Shop, flow: WriteFlow):
    request = approved(flow, shop, "orders", **set_status("lost"))
    rule = {"status": {"$in": ["pending", "paid"]}}
    shop.admin[shop.name].command("collMod", "orders", validator=rule)
    try:
        before = shop.contents()
        with pytest.raises(QueryFailed, match="validation rules"):
            flow.execute(request.id, shop.context(), "ana")
        assert shop.contents() == before
    finally:
        shop.admin[shop.name].command("collMod", "orders", validator={})


def test_a_slow_change_is_stopped_and_undone(shop: Shop, store: SqliteStateStore):
    flow = WriteFlow(store, "shop", shop.adapter())
    request = approved(flow, shop, "orders", **set_status("cancelled"))
    before = shop.contents()
    hurried = WriteFlow(store, "shop", shop.adapter(), WriteLimits(statement_timeout_ms=1))
    with pytest.raises(QueryTimeout, match="1 ms"):
        hurried.execute(request.id, shop.context(), "ana")
    assert shop.contents() == before


def test_the_answer_to_the_commit_is_lost(
    shop: Shop, flow: WriteFlow, store: SqliteStateStore, monkeypatch: pytest.MonkeyPatch
):
    real = ClientSession.commit_transaction

    def commit_and_lose_the_answer(session: ClientSession) -> None:
        real(session)
        raise AutoReconnect("connection closed")

    monkeypatch.setattr(ClientSession, "commit_transaction", commit_and_lose_the_answer)
    more = {"filter": {"_id": 1}, "update": {"$inc": {"points": 1}}}
    request = approved(flow, shop, "customers", update_many=more)
    with pytest.raises(WriteOutcomeUnknown):
        flow.execute(request.id, shop.context(), "ana")
    current = stored(store, request)
    assert current.state == WriteState.EXECUTING
    assert current.outcome is not None
    assert current.outcome.error_code == "write_outcome_unknown"
    assert committed(shop, current.outcome.transaction_id)
    # Trying again must not run it a second time.
    assert flow.execute(request.id, shop.context(), "ana") == current
    assert shop["customers"].find_one({"_id": 1})["points"] == 6


def test_a_refused_commit_is_a_rollback(
    shop: Shop, flow: WriteFlow, store: SqliteStateStore, monkeypatch: pytest.MonkeyPatch
):
    """The server gave up on the transaction, for example because it was open too long."""
    real = ClientSession.commit_transaction

    def commit_too_late(session: ClientSession) -> None:
        # Only this test's user: other tests may be running on the same server.
        user = {"user": f"{shop.name}_write", "db": "admin"}
        shop.admin.admin.command("killAllSessions", [user])
        real(session)

    monkeypatch.setattr(ClientSession, "commit_transaction", commit_too_late)
    request = approved(flow, shop, "orders", **set_status("cancelled"))
    before = shop.contents()
    with pytest.raises(QueryFailed, match="NoSuchTransaction"):
        flow.execute(request.id, shop.context(), "ana")
    assert shop.contents() == before
    current = stored(store, request)
    assert current.state == WriteState.ROLLED_BACK
    assert current.outcome is not None
    assert not committed(shop, current.outcome.transaction_id)


class FailingStore(SqliteStateStore):
    def transition_write(
        self, request_id: str, from_state: WriteState, to_state: WriteState, **fields: Any
    ) -> bool:
        if from_state == to_state == WriteState.EXECUTING:
            raise StateStoreFailed("database or disk is full")
        return super().transition_write(request_id, from_state, to_state, **fields)


def test_a_session_id_that_cannot_be_stored_means_no_commit(shop: Shop, tmp_path: Path):
    flow = WriteFlow(FailingStore(tmp_path / "writes.db"), "shop", shop.adapter())
    request = approved(flow, shop, "orders", **set_status("cancelled"))
    before = shop.contents()
    with pytest.raises(StateStoreFailed):
        flow.execute(request.id, shop.context(), "ana")
    assert shop.contents() == before
