"""Glossary and verified queries kept in step with retrieval; feedback and promotion."""

from datetime import UTC, datetime

import pytest
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.errors import GuardRejected, NotFound
from dbsay.guard import GuardContext
from dbsay.models import GlossaryTerm, TableRef, VerifiedQuery
from dbsay.observability.trace import Span, Trace
from dbsay.retrieval.knowledge import Curator, KnowledgeBase, KnowledgeConfig
from dbsay.store.sqlite import SqliteStateStore

pytestmark = pytest.mark.unit

RENTAL = TableRef(schema="public", name="rental")
CONTEXT = GuardContext({RENTAL: {"rental_id": "integer", "status": "text"}})
NOW = datetime(2026, 12, 22, tzinfo=UTC)
LATE = GlossaryTerm(
    term="Late rental", definition="Not back after 7 days.", sql_hint="rental.status = 'late'"
)
OPEN_RENTALS = "How many rentals are open?"


def build(connection_id: str = "shop") -> tuple[Curator, KnowledgeBase, SqliteStateStore]:
    store = SqliteStateStore(None)
    config = KnowledgeConfig(min_term_score=0.99, min_example_score=0.99)
    knowledge = KnowledgeBase(FakeEmbedder(), (), (), (), config)
    curator = Curator(store, connection_id, knowledge, lambda: CONTEXT, clock=lambda: NOW)
    return curator, knowledge, store


def answered(store: SqliteStateStore, sql: str, outcome: str = "answer") -> str:
    span = Span(name="generate", started_at=NOW, duration_ms=1, outputs={"sql": sql})
    trace = Trace(
        id="t1",
        connection_id="shop",
        created_at=NOW,
        caller="ana",
        question="and open ones?",
        standalone_question=OPEN_RENTALS,
        outcome=outcome,
        spans=(span,),
    )
    store.save_trace(trace)
    return trace.id


def test_terms_are_added_edited_listed_and_removed():
    curator, knowledge, _ = build()
    curator.save_term(LATE)
    assert curator.terms() == [LATE]
    assert knowledge.find("late rental count", CONTEXT).glossary == (LATE,)
    edited = LATE.model_copy(update={"term": "LATE RENTAL", "definition": "Not back after 5 days."})
    curator.save_term(edited)
    assert curator.terms() == [edited]
    curator.remove_term("late rental")
    assert curator.terms() == []
    assert knowledge.find("late rental count", CONTEXT).glossary == ()
    with pytest.raises(NotFound):
        curator.remove_term("late rental")


def test_verified_queries_are_checked_and_found():
    curator, knowledge, _ = build()
    saved = curator.save_verified_query(
        VerifiedQuery(id="vq-1", question=OPEN_RENTALS, sql="select count(*) from rental")
    )
    assert saved.tables == (RENTAL,)
    assert curator.verified_queries() == [saved]
    assert knowledge.find(OPEN_RENTALS, CONTEXT).examples[0].sql == saved.sql
    curator.remove_verified_query("vq-1")
    assert knowledge.find(OPEN_RENTALS, CONTEXT).examples == ()
    with pytest.raises(NotFound):
        curator.remove_verified_query("vq-1")


@pytest.mark.parametrize(
    "sql",
    ["delete from rental where rental_id = 1", "select wages from staff", "drop table rental"],
)
def test_a_verified_query_must_be_a_read_the_guard_accepts(sql: str):
    curator, _, _ = build()
    with pytest.raises(GuardRejected):
        curator.save_verified_query(VerifiedQuery(id="vq-1", question="q", sql=sql))
    assert curator.verified_queries() == []


def test_feedback_is_kept_on_the_trace():
    curator, _, store = build()
    trace_id = answered(store, "select count(*) from rental")
    assert curator.feedback(trace_id, correct=False).feedback is False
    curator.feedback(trace_id, correct=True)
    stored = store.trace(trace_id)
    assert stored is not None
    assert stored.feedback is True
    with pytest.raises(NotFound):
        curator.feedback("no such trace", correct=True)


def test_a_confirmed_answer_is_promoted_and_retrieved():
    curator, knowledge, store = build()
    trace_id = answered(store, "select count(*) from rental where status = 'open'")
    curator.feedback(trace_id, correct=True)
    promoted = curator.promote(trace_id)
    assert (promoted.question, promoted.source, promoted.last_confirmed_at) == (
        OPEN_RENTALS,
        "user_feedback",
        NOW,
    )
    assert curator.verified_queries() == [promoted]
    assert knowledge.find(OPEN_RENTALS, CONTEXT).examples[0].sql == promoted.sql


def test_only_answers_marked_correct_are_promoted():
    curator, _, store = build()
    trace_id = answered(store, "select count(*) from rental")
    with pytest.raises(NotFound):
        curator.promote(trace_id)
    curator.feedback(trace_id, correct=False)
    with pytest.raises(NotFound):
        curator.promote(trace_id)
    store.save_trace(store.trace(trace_id).model_copy(update={"outcome": "clarification"}))  # type: ignore[union-attr]
    curator.feedback(trace_id, correct=True)
    with pytest.raises(NotFound):
        curator.promote(trace_id)


def test_traces_of_another_connection_are_not_seen():
    curator, _, store = build(connection_id="other")
    trace_id = answered(store, "select count(*) from rental")
    with pytest.raises(NotFound):
        curator.feedback(trace_id, correct=True)


def test_stored_knowledge_is_loaded_at_the_start():
    store = SqliteStateStore(None)
    store.save_term("shop", LATE)
    knowledge = KnowledgeBase(FakeEmbedder(), (), (), (), KnowledgeConfig(min_term_score=0.99))
    Curator(store, "shop", knowledge, lambda: CONTEXT)
    assert knowledge.find("late rental", CONTEXT).glossary == (LATE,)
