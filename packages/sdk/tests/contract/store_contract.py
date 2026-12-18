"""What every StateStore must do (LLD 6.4).

A test module for one implementation subclasses StoreContract and gives it a `make_store`
fixture. Phase 3 runs the same tests against the Postgres store.
"""

import itertools
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import numpy as np
import pytest
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.errors import WriteConflict
from dbsay.jobs.base import JobStatus
from dbsay.models import (
    Chunk,
    ColumnRecord,
    GlossaryTerm,
    Relationship,
    TableRecord,
    TableRef,
    Turn,
    VerifiedQuery,
)
from dbsay.observability.trace import Span, Trace
from dbsay.store.base import StateStore
from dbsay.writes.models import TRANSITIONS, WriteOutcome, WritePreview, WriteRequest, WriteState

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
CUSTOMER = TableRef(schema="shop", name="customer")
RENTAL = TableRef(schema="shop", name="rental")


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


MakeStore = Callable[[Clock], StateStore]


def table(ref: TableRef, digest: str = "h1", description: str | None = None) -> TableRecord:
    return TableRecord(
        ref=ref,
        kind="table",
        columns=(ColumnRecord(name="id", data_type="integer", nullable=False),),
        primary_key=("id",),
        struct_hash=digest,
        description=description,
    )


def save_chunks(store: StateStore, version: str, *texts: str, kind: str = "table") -> None:
    chunks = [Chunk(id=f"{kind}:{text}", kind=kind, ref=text, text=text) for text in texts]  # type: ignore[arg-type]
    store.save_chunks(version, chunks, FakeEmbedder().embed_documents(list(texts)), "fake")


def request(**changes: Any) -> WriteRequest:
    values: dict[str, Any] = {
        "id": "w1",
        "connection_id": "shop",
        "requested_by": "ana",
        "sql": "DELETE FROM rental WHERE rental_id = 4",
        "sql_hash": "hash",
        "preview": WritePreview(
            affected_rows=1, sample_rows=({"rental_id": 4},), cascades=(), triggers=()
        ),
        "ids_hash": "ids",
        "idempotency_key": "key",
        "expires_at": NOW + timedelta(seconds=600),
        "created_at": NOW,
        "updated_at": NOW,
    }
    return WriteRequest(**{**values, **changes})


def job(job_id: str, created: datetime = NOW, kind: str = "ingest", **changes: Any) -> JobStatus:
    return JobStatus(
        id=job_id,
        connection_id="shop",
        kind=kind,
        created_at=created,
        updated_at=created,
        **changes,
    )


class StoreContract:
    @pytest.fixture
    def clock(self) -> Clock:
        return Clock()

    @pytest.fixture
    def store(self, make_store: MakeStore, clock: Clock) -> StateStore:
        return make_store(clock)

    # Schema versions

    def test_a_new_version_is_not_active_until_activated(self, store: StateStore) -> None:
        version = store.create_version("shop")
        assert store.active_version("shop") is None
        store.activate(version)
        assert store.active_version("shop") == version
        assert store.active_version("other") is None

    def test_activating_keeps_one_version_back(self, store: StateStore) -> None:
        first = store.create_version("shop")
        save_chunks(store, first, "film")
        store.activate(first)
        second = store.create_version("shop")
        save_chunks(store, second, "film")
        store.activate(second)
        third = store.create_version("shop")
        assert len(store.keyword_search(first, "film", 5, ["table"])) == 1
        store.activate(third)
        assert store.keyword_search(first, "film", 5, ["table"]) == []
        assert len(store.keyword_search(second, "film", 5, ["table"])) == 1

    def test_a_version_that_is_still_building_survives_an_older_one(
        self, store: StateStore
    ) -> None:
        older, newer = store.create_version("shop"), store.create_version("shop")
        save_chunks(store, newer, "film")
        store.activate(older)
        assert len(store.keyword_search(newer, "film", 5, ["table"])) == 1
        store.activate(newer)
        assert store.active_version("shop") == newer

    def test_connections_do_not_touch_each_other(self, store: StateStore) -> None:
        mine, theirs = store.create_version("shop"), store.create_version("other")
        store.activate(theirs)
        store.activate(mine)
        assert (store.active_version("shop"), store.active_version("other")) == (mine, theirs)

    def test_tables_come_back_sorted_and_replaced(self, store: StateStore) -> None:
        version = store.create_version("shop")
        store.save_tables(version, [table(RENTAL), table(CUSTOMER)])
        store.save_tables(version, [table(RENTAL, description="Rentals.")])
        assert [t.ref for t in store.tables(version)] == [CUSTOMER, RENTAL]
        assert store.tables(version)[1].description == "Rentals."

    def test_known_tables_include_unfinished_versions(self, store: StateStore) -> None:
        old = store.create_version("shop")
        store.save_tables(old, [table(CUSTOMER, "h1", "Old.")])
        store.activate(old)
        building = store.create_version("shop")
        store.save_tables(building, [table(CUSTOMER, "h1", "New."), table(RENTAL, "h2")])
        known = store.known_tables("shop")
        assert known["shop.customer", "h1"].description == "New."
        assert ("shop.rental", "h2") in known
        assert store.known_tables("other") == {}

    def test_relationships_are_replaced_per_version(self, store: StateStore) -> None:
        version = store.create_version("shop")
        link = Relationship(
            source=RENTAL,
            source_columns=("customer_id",),
            target=CUSTOMER,
            target_columns=("id",),
            kind="declared",
        )
        store.save_relationships(version, [link, link])
        store.save_relationships(version, [link])
        assert store.relationships(version) == [link]
        assert store.relationships(store.create_version("shop")) == []

    # Chunks

    def test_searches_see_only_their_version_and_kinds(self, store: StateStore) -> None:
        old, new = store.create_version("shop"), store.create_version("shop")
        save_chunks(store, old, "film rental")
        save_chunks(store, new, "film store", "staff")
        save_chunks(store, new, "film club", kind="glossary")
        query = FakeEmbedder().embed_query("film store")
        assert [hit.chunk.ref for hit in store.keyword_search(new, "film", 5, ["table"])] == [
            "film store"
        ]
        assert store.vector_search(new, query, 1, ["table"])[0].chunk.ref == "film store"
        both = store.vector_search(new, query, 5, ["table", "glossary"])
        assert {hit.chunk.kind for hit in both} == {"table", "glossary"}
        assert [hit.score for hit in both] == sorted((hit.score for hit in both), reverse=True)
        assert store.vector_search(new, query, 5, ["column"]) == []

    @pytest.mark.parametrize("query", ['film" OR "x', "film*", "NEAR(film)", "", "film AND"])
    def test_search_syntax_in_a_question_is_plain_text(self, store: StateStore, query: str) -> None:
        version = store.create_version("shop")
        save_chunks(store, version, "film")
        assert len(store.keyword_search(version, query, 5, ["table"])) == ("film" in query)

    def test_saving_a_chunk_again_replaces_it(self, store: StateStore) -> None:
        version = store.create_version("shop")
        save_chunks(store, version, "film")
        changed = Chunk(id="table:film", kind="table", ref="film", text="cinema")
        store.save_chunks(version, [changed], FakeEmbedder().embed_documents(["cinema"]), "fake")
        assert store.keyword_search(version, "film", 5, ["table"]) == []
        assert len(store.keyword_search(version, "cinema", 5, ["table"])) == 1
        query = FakeEmbedder().embed_query("cinema")
        assert store.vector_search(version, query, 5, ["table"])[0].chunk.text == "cinema"

    def test_known_vectors_are_found_by_text_and_model(self, store: StateStore) -> None:
        save_chunks(store, store.create_version("shop"), "film")
        found = store.known_vectors(["film", "staff"], "fake")
        assert list(found) == ["film"]
        assert np.allclose(found["film"], FakeEmbedder().embed_query("film"))
        assert store.known_vectors(["film"], "another model") == {}

    # Jobs

    def test_jobs_are_saved_and_the_latest_is_found(self, store: StateStore) -> None:
        store.save_job(job("j1"))
        store.save_job(job("j2", NOW + timedelta(seconds=1)))
        store.save_job(job("j3", NOW + timedelta(seconds=2), kind="other"))
        store.save_job(job("j2", NOW + timedelta(seconds=1), state="running", done=3, total=9))
        latest = store.latest_job("shop", "ingest")
        assert latest is not None
        assert (latest.id, latest.state, latest.done) == ("j2", "running", 3)
        assert store.job("j1") == job("j1")
        assert store.job("missing") is None
        assert store.latest_job("other", "ingest") is None

    # Knowledge

    def test_glossary_terms_are_kept_per_connection_and_name(self, store: StateStore) -> None:
        term = GlossaryTerm(term="Active customer", definition="Rented in the last 30 days.")
        store.save_term("shop", term)
        store.save_term("shop", term.model_copy(update={"term": "active CUSTOMER"}))
        store.save_term("other", term)
        assert [t.term for t in store.glossary("shop")] == ["active CUSTOMER"]
        assert store.remove_term("shop", "ACTIVE customer")
        assert not store.remove_term("shop", "active customer")
        assert store.glossary("shop") == []
        assert len(store.glossary("other")) == 1

    def test_verified_queries_are_kept_per_connection(self, store: StateStore) -> None:
        query = VerifiedQuery(id="q1", question="How many?", sql="select 1", tables=(CUSTOMER,))
        store.save_verified_query("shop", query)
        store.save_verified_query("shop", query.model_copy(update={"sql": "select 2"}))
        assert store.verified_queries("shop") == [query.model_copy(update={"sql": "select 2"})]
        assert store.verified_queries("other") == []
        assert not store.remove_verified_query("other", "q1")
        assert store.remove_verified_query("shop", "q1")
        assert store.verified_queries("shop") == []

    # Writes

    def test_a_write_request_survives_the_round_trip(self, store: StateStore) -> None:
        store.create_write(request())
        assert store.write("w1") == request()
        assert store.write("other") is None

    def test_an_idempotency_key_is_used_once(self, store: StateStore) -> None:
        store.create_write(request())
        with pytest.raises(WriteConflict, match="idempotency key"):
            store.create_write(request(id="w2"))
        assert store.write("w2") is None

    @pytest.mark.parametrize(("start", "end"), list(itertools.product(WriteState, repeat=2)))
    def test_only_listed_transitions_exist(
        self, store: StateStore, clock: Clock, start: WriteState, end: WriteState
    ) -> None:
        store.create_write(request(state=start))
        if end == WriteState.EXPIRED:
            clock.now = NOW + timedelta(hours=1)
        if (start, end) in TRANSITIONS:
            assert store.transition_write("w1", start, end, actor="ana")
        else:
            with pytest.raises(ValueError, match="can't go from"):
                store.transition_write("w1", start, end, actor="ana")
        stored = store.write("w1")
        assert stored is not None
        assert stored.state == (end if (start, end) in TRANSITIONS else start)

    def test_a_transition_from_the_wrong_state_changes_nothing(self, store: StateStore) -> None:
        store.create_write(request())
        assert not store.transition_write(
            "w1", WriteState.APPROVED, WriteState.EXECUTING, actor="ana"
        )
        assert not store.transition_write(
            "w2", WriteState.PREVIEWED, WriteState.APPROVED, actor="ana"
        )
        assert not store.transition_write(
            "w1", WriteState.PREVIEWED, WriteState.APPROVED, actor="ana", sql_hash="other"
        )
        assert store.write("w1") == request()
        assert [event.action for event in store.audit_events("w1")] == ["previewed"]

    @pytest.mark.parametrize(("age", "open_"), [(599.999999, True), (600, False), (601, False)])
    def test_the_deadline_is_exclusive(
        self, store: StateStore, clock: Clock, age: float, open_: bool
    ) -> None:
        store.create_write(request())
        clock.now = NOW + timedelta(seconds=age)
        expired = store.transition_write(
            "w1", WriteState.PREVIEWED, WriteState.EXPIRED, actor="ana"
        )
        assert expired is not open_
        approved = store.transition_write(
            "w1", WriteState.PREVIEWED, WriteState.APPROVED, actor="ana"
        )
        assert approved is open_

    def test_the_deadline_is_compared_in_utc(self, store: StateStore, clock: Clock) -> None:
        india = timezone(timedelta(hours=5, minutes=30))
        store.create_write(request())
        clock.now = (NOW + timedelta(minutes=5)).astimezone(india)
        assert store.transition_write("w1", WriteState.PREVIEWED, WriteState.APPROVED, actor="a")

    def test_one_of_many_threads_wins(self, store: StateStore) -> None:
        store.create_write(request(state=WriteState.APPROVED))
        barrier = threading.Barrier(8)

        def start(number: int) -> bool:
            barrier.wait()
            return store.transition_write(
                "w1", WriteState.APPROVED, WriteState.EXECUTING, actor=f"worker {number}"
            )

        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(start, range(8)))
        assert results.count(True) == 1
        assert len(store.audit_events("w1")) == 2

    def test_the_audit_log_records_each_step_without_samples(self, store: StateStore) -> None:
        store.create_write(request())
        store.transition_write(
            "w1",
            WriteState.PREVIEWED,
            WriteState.APPROVED,
            actor="ben",
            approved_by="ben",
            approval_kind="second_person",
        )
        first, second = store.audit_events("w1")
        assert (first.actor, first.action, second.actor, second.action) == (
            "ana",
            "previewed",
            "ben",
            "approved",
        )
        assert second.details["approved_by"] == "ben"
        assert "sample_rows" not in second.details["preview"]

    def test_an_outcome_is_kept(self, store: StateStore) -> None:
        store.create_write(request(state=WriteState.EXECUTING))
        outcome = WriteOutcome(transaction_id="77")
        assert store.transition_write(
            "w1", WriteState.EXECUTING, WriteState.EXECUTING, actor="ana", outcome=outcome
        )
        stored = store.write("w1")
        assert stored is not None
        assert stored.outcome == outcome

    # Conversations and traces

    def test_turns_come_back_oldest_first_and_limited(self, store: StateStore) -> None:
        for number in range(5):
            store.save_turn("shop", "c1", Turn(question=f"q{number}", sql=f"select {number}"))
        store.save_turn("shop", "c2", Turn(question="other", sql="select 9"))
        assert [turn.question for turn in store.turns("shop", "c1", 3)] == ["q2", "q3", "q4"]
        assert store.turns("other", "c1", 3) == []

    def test_traces_are_kept_and_listed_newest_first(self, store: StateStore) -> None:
        span = Span(name="generate", started_at=NOW, duration_ms=12.5, outputs={"sql": "select"})
        traces = [
            Trace(
                id=f"t{n}",
                connection_id="shop",
                created_at=NOW + timedelta(seconds=n),
                caller="ana",
                question="How many?",
                spans=(span,),
            )
            for n in range(3)
        ]
        for trace in traces:
            store.save_trace(trace)
        assert store.trace("t1") == traces[1]
        assert store.trace("missing") is None
        assert [trace.id for trace in store.latest_traces("shop", 2)] == ["t2", "t1"]
