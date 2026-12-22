"""The whole pipeline with a scripted model and a fake database."""

import json
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest
from dbsay.adapters.base import ReadResult
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.errors import GenerationFailed
from dbsay.guard import GuardContext
from dbsay.ingestion.pipeline import ingest
from dbsay.llm import FakeLLMClient
from dbsay.models import GlossaryTerm, RawColumn, RawTable, TableRef, Turn
from dbsay.pipeline.generate import Example, Refusal
from dbsay.pipeline.orchestrator import Answer, Catalog, Clarification, Pipeline, PipelineConfig
from dbsay.pipeline.understand import Calendar
from dbsay.retrieval.hybrid import Retriever
from dbsay.retrieval.knowledge import KnowledgeBase, KnowledgeConfig
from dbsay.store.sqlite import SqliteStateStore
from proto.evals.dataset import load_dataset, load_verified_queries
from proto.evals.leakage import find_leaks

pytestmark = pytest.mark.unit

TODAY = Calendar(as_of=date(2022, 8, 24))
COMPLETE = json.dumps({"status": "complete", "assumptions": ["all stores"]})
ROW_VALUE = "row value 4711"


def ref(name: str) -> TableRef:
    return TableRef(schema="public", name=name)


def table(name: str, *columns: str) -> RawTable:
    return RawTable(
        ref=ref(name),
        kind="table",
        columns=tuple(RawColumn(name=c, data_type="text", nullable=True) for c in columns),
        row_estimate=10,
    )


TABLES = [table("rental", "rental_id", "status"), table("staff", "staff_id", "salary")]
GLOSSARY = [
    GlossaryTerm(term="open rental", definition="not back yet", sql_hint="rental.status = 'out'"),
    GlossaryTerm(term="wage bill", definition="all salaries", sql_hint="sum(staff.salary)"),
]


class Source:
    values = SimpleNamespace(
        first_values=lambda *_: [], distinct_values=lambda *_: None, estimate=lambda *_: None
    )
    overlaps = SimpleNamespace()

    def tables(self) -> list[RawTable]:
        return TABLES


def build(
    monkeypatch: pytest.MonkeyPatch, *replies: str, rows: int = 1, **config: Any
) -> tuple[Pipeline, FakeLLMClient]:
    monkeypatch.setattr(
        "dbsay.ingestion.pipeline.profile_columns", lambda raw, *_, **__: _no_profiles(raw)
    )
    embedder = FakeEmbedder()
    store = SqliteStateStore(None)
    version = ingest(Source(), store, embedder, "shop").version_id
    client = FakeLLMClient(replies)
    catalog = Catalog(store.tables(version), store.relationships(version))
    knowledge = KnowledgeBase(embedder, GLOSSARY, config=KnowledgeConfig(min_term_score=2))
    database: Any = SimpleNamespace(
        run_read=lambda *_: ReadResult(("status",), [(ROW_VALUE,)] * rows, False, 1.0)
    )
    settings = PipelineConfig(tools=False, **config)
    retriever = Retriever(store, version, embedder)
    return Pipeline(client, catalog, retriever, knowledge, database, settings), client


def _no_profiles(raw: RawTable) -> dict[str, Any]:
    return {c.name: SimpleNamespace(pii="none", distinct=None) for c in raw.columns}


def sql(text: str) -> str:
    return json.dumps({"sql": text, "explanation": "e", "assumptions": ["all stores", "b"]})


def everything_sent(client: FakeLLMClient) -> str:
    return "\n".join(message.content for request in client.requests for message in request)


def test_answer(monkeypatch: pytest.MonkeyPatch):
    pipeline, client = build(monkeypatch, COMPLETE, sql("select status from rental"))
    answer = pipeline.ask("status of each rental", TODAY)
    assert isinstance(answer, Answer)
    assert answer.result.rows == [(ROW_VALUE,)]
    assert answer.assumptions == ("all stores", "b")
    assert ROW_VALUE not in everything_sent(client)
    assert "Already assumed" in client.requests[1][1].content


def test_unclear_question_stops_before_any_sql(monkeypatch: pytest.MonkeyPatch):
    verdict = {
        "status": "needs_clarification",
        "clarifying_question": "Best by what?",
        "options": ["money", "rentals"],
    }
    pipeline, client = build(monkeypatch, json.dumps(verdict))
    answer = pipeline.ask("the best rentals", TODAY)
    assert isinstance(answer, Clarification)
    assert (answer.reason, answer.options) == ("incomplete", ("money", "rentals"))
    assert len(client.requests) == 1


def test_asking_without_a_question_counts_as_complete(monkeypatch: pytest.MonkeyPatch):
    verdict = json.dumps({"status": "needs_clarification"})
    pipeline, _ = build(monkeypatch, verdict, sql("select status from rental"))
    assert isinstance(pipeline.ask("rentals", TODAY), Answer)


def test_suspicious_result_becomes_a_question(monkeypatch: pytest.MonkeyPatch):
    pipeline, client = build(
        monkeypatch,
        COMPLETE,
        sql("select r.status from rental r join staff s on s.staff_id = r.rental_id"),
        rows=50,
    )
    answer = pipeline.ask("status of each rental", TODAY)
    assert isinstance(answer, Clarification)
    assert answer.reason == "logical_warning"
    assert answer.sql is not None
    assert ROW_VALUE not in everything_sent(client) + answer.clarifying_question


def test_follow_up_is_rewritten_first(monkeypatch: pytest.MonkeyPatch):
    rewritten = json.dumps({"standalone_question": "Rentals in May by staff", "changed": True})
    pipeline, client = build(monkeypatch, rewritten, completeness=False)
    history = [Turn(question=f"question {n}", sql="select 1") for n in range(8)]
    prepared = pipeline.prepare("and in May?", TODAY, history=history)
    assert prepared.standalone_question == "Rentals in May by staff"
    assert prepared.verdict is None
    assert "question 7" in everything_sent(client)
    assert "question 1\n" not in everything_sent(client)


def test_hidden_table_never_reaches_a_prompt(monkeypatch: pytest.MonkeyPatch):
    replies = [COMPLETE, *[sql("select salary from staff")] * 3]
    pipeline, client = build(monkeypatch, *replies)
    with pytest.raises(GenerationFailed):
        pipeline.ask(
            "wage bill and salary of staff", TODAY, allowed_tables=frozenset({ref("rental")})
        )
    before_the_reply = client.requests[0] + client.requests[1]
    sent = "\n".join(message.content for message in before_the_reply)
    assert "public.rental" in sent
    assert "public.staff" not in sent
    assert "all salaries" not in sent


def test_refusal_is_passed_on(monkeypatch: pytest.MonkeyPatch):
    reply = json.dumps({"cannot_answer": "no weather data"})
    pipeline, _ = build(monkeypatch, COMPLETE, reply)
    assert pipeline.ask("weather?", TODAY) == Refusal(reason="no weather data")


def context(*allowed: str) -> GuardContext:
    return GuardContext(
        {t.ref: {c.name: c.data_type for c in t.columns} for t in TABLES},
        allowed_tables=frozenset(map(ref, allowed)),
    )


@pytest.mark.parametrize("question", ["Open rentals?", "how many OPEN RENTAL rows"])
def test_a_named_term_is_found_whatever_its_score(question: str):
    base = KnowledgeBase(FakeEmbedder(), GLOSSARY, config=KnowledgeConfig(min_term_score=2))
    assert base.find(question, context("rental")).glossary == (GLOSSARY[0],)


def test_tables_of_a_named_term_are_always_there(monkeypatch: pytest.MonkeyPatch):
    pipeline, _ = build(monkeypatch, completeness=False)
    prepared = pipeline.prepare("wage bill", TODAY)
    assert prepared.knowledge.needed_tables == (ref("staff"),)
    assert prepared.tables.seeds[0].ref == ref("staff")
    hidden = pipeline.prepare("wage bill", TODAY, allowed_tables=frozenset({ref("rental")}))
    assert hidden.knowledge.needed_tables == ()


def test_a_term_on_a_hidden_table_with_a_visible_namesake_is_left_out():
    visible, hidden = ref("staff"), TableRef(schema="hr", name="staff")
    guard_context = GuardContext(
        {visible: {"salary": "text"}, hidden: {"salary": "text"}},
        allowed_tables=frozenset({visible}),
    )
    terms = [
        GlossaryTerm(term="pay", definition="d", sql_hint="sum(hr.staff.salary)"),
        GlossaryTerm(term="cost", definition="d", sql_hint="exists (select 1 from hr.staff)"),
        GlossaryTerm(term="wage bill", definition="d", sql_hint="sum(staff.salary)"),
    ]
    base = KnowledgeBase(FakeEmbedder(), terms)
    assert base.terms_for(guard_context) == [terms[2]]


def test_examples_on_hidden_tables_are_left_out():
    examples = [
        Example(question="salary list", sql="select salary from staff"),
        Example(question="salary list of rentals", sql="select status from rental"),
    ]
    config = KnowledgeConfig(top_examples=1, min_example_score=0)
    base = KnowledgeBase(FakeEmbedder(), (), examples, (), config)
    assert base.find("salary list", context("rental")).examples == (examples[1],)
    assert base.find("salary list", context("rental", "staff")).examples == (examples[0],)


def test_leaks_are_found():
    queries, questions = load_verified_queries("pagila"), load_dataset("pagila").questions
    copied = queries[0].model_copy(update={"question": questions[3].question})
    leaks = find_leaks(FakeEmbedder(), [copied, queries[1]], questions)
    assert [(query, question) for query, question, _ in leaks] == [("vq-001", "pg-004")]
    assert find_leaks(FakeEmbedder(), [], questions) == []
