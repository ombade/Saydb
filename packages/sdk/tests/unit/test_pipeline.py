"""The whole pipeline with a scripted model and a fake database."""

import json
import logging
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest
from dbsay.adapters.base import ReadResult
from dbsay.config import BudgetConfig, DbSayConfig, LLMConfig
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.errors import (
    BudgetExceeded,
    ConfigError,
    GenerationFailed,
    QueryFailed,
    WriteConflict,
    WritesDisabled,
)
from dbsay.evals.dataset import load_dataset, load_verified_queries
from dbsay.evals.leakage import find_leaks
from dbsay.guard import GuardContext
from dbsay.ingestion.pipeline import ingest
from dbsay.llm import FakeLLMClient, QuestionBudget
from dbsay.models import GlossaryTerm, RawColumn, RawTable, TableRecord, TableRef, Turn
from dbsay.observability.logging import TraceFields
from dbsay.pipeline.generate import Example, Refusal
from dbsay.pipeline.orchestrator import (
    Answer,
    Catalog,
    Clarification,
    Pipeline,
    PipelineConfig,
    Refreshed,
    WriteProposal,
)
from dbsay.pipeline.structure import SchemaAnswer, may_be_about_structure
from dbsay.pipeline.understand import Calendar
from dbsay.retrieval.hybrid import Retriever
from dbsay.retrieval.knowledge import KnowledgeBase, KnowledgeConfig
from dbsay.store.sqlite import SqliteStateStore
from dbsay.writes.flow import WriteFlow
from dbsay.writes.models import WritePreview, WriteState
from pydantic import SecretStr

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
        primary_key=columns[:1],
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
    monkeypatch: pytest.MonkeyPatch,
    *replies: str,
    rows: int = 1,
    database: Any = None,
    refresher: Any = None,
    store: SqliteStateStore | None = None,
    writes: bool = False,
    **config: Any,
) -> tuple[Pipeline, FakeLLMClient]:
    monkeypatch.setattr(
        "dbsay.ingestion.pipeline.profile_columns", lambda raw, *_, **__: _no_profiles(raw)
    )
    embedder = FakeEmbedder()
    store = store or SqliteStateStore(None)
    version = ingest(Source(), store, embedder, "shop").version_id
    client = FakeLLMClient(replies)
    catalog = Catalog(store.tables(version), store.relationships(version))
    knowledge = KnowledgeBase(embedder, GLOSSARY, config=KnowledgeConfig(min_term_score=2))
    database = database or SimpleNamespace(
        run_read=lambda *_: ReadResult(("status",), [(ROW_VALUE,)] * rows, False, 1.0)
    )
    settings = PipelineConfig(tools=False, **config)
    retriever = Retriever(store, version, embedder)
    flow = WriteFlow(store, settings.connection_id, database) if writes else None
    pipeline = Pipeline(
        client,
        catalog,
        retriever,
        knowledge,
        database,
        settings,
        store=store,
        refresher=refresher,
        writes=flow,
    )
    return pipeline, client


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


def test_an_answer_names_the_glossary_terms_it_was_given(monkeypatch: pytest.MonkeyPatch):
    pipeline, _ = build(monkeypatch, COMPLETE, sql("select count(*) from rental"))
    answer = pipeline.ask("how many open rentals", TODAY)
    assert isinstance(answer, Answer)
    assert answer.glossary_terms == ("open rental",)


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
    refusal = pipeline.ask("weather?", TODAY)
    assert isinstance(refusal, Refusal)
    assert refusal.reason == "no weather data"


def test_a_rejected_query_is_written_again(monkeypatch: pytest.MonkeyPatch):
    pipeline, client = build(
        monkeypatch, COMPLETE, sql("select wrong from rental"), sql("select status from rental")
    )
    answer = pipeline.ask("status of each rental", TODAY)
    assert isinstance(answer, Answer)
    assert answer.draft.sql == "select status from rental"
    assert "wrong" in client.requests[-1][-1].content


def test_running_out_of_budget_is_raised_and_traced(monkeypatch: pytest.MonkeyPatch):
    store = SqliteStateStore(None)
    pipeline, _ = build(monkeypatch, COMPLETE, sql("select status from rental"), store=store)
    budget = QuestionBudget(BudgetConfig(max_llm_calls_per_question=1))
    with pytest.raises(BudgetExceeded):
        pipeline.ask("status of each rental", TODAY, budget=budget)
    (trace,) = store.latest_traces("default", 5)
    assert trace.outcome == "budget_exceeded"
    assert [span.name for span in trace.spans] == [
        "rewrite",
        "retrieve",
        "completeness",
        "generate",
    ]
    assert trace.spans[-1].error == "budget_exceeded"


def test_an_empty_result_is_an_answer(monkeypatch: pytest.MonkeyPatch):
    pipeline, _ = build(monkeypatch, COMPLETE, sql("select status from rental"), rows=0)
    answer = pipeline.ask("status of each rental", TODAY)
    assert isinstance(answer, Answer)
    assert answer.result.rows == []
    assert not any(warning.blocking for warning in answer.warnings)


class Database:
    """Fails with the given errors first, then returns one row."""

    def __init__(self, *errors: QueryFailed) -> None:
        self.errors = list(errors)
        self.queries: list[str] = []

    def run_read(self, guarded: Any, limits: Any) -> ReadResult:
        self.queries.append(guarded.sql)
        if self.errors:
            raise self.errors.pop(0)
        return ReadResult(("status",), [(ROW_VALUE,)], False, 1.0)


GONE = QueryFailed('column "status" does not exist', sqlstate="42703")


class Refresher:
    """Renames rental.status to rental.state, as if someone altered the table."""

    def __init__(self, store: SqliteStateStore) -> None:
        self.store = store
        self.asked: list[frozenset[TableRef]] = []

    def refresh(self, tables: frozenset[TableRef]) -> Refreshed:
        self.asked.append(tables)
        version = self.store.active_version("shop")
        assert version is not None
        records = [_renamed(record) for record in self.store.tables(version)]
        catalog = Catalog(records, self.store.relationships(version))
        return Refreshed(catalog, Retriever(self.store, version, FakeEmbedder()))


def _renamed(record: TableRecord) -> TableRecord:
    columns = tuple(
        column.model_copy(update={"name": "state"}) if column.name == "status" else column
        for column in record.columns
    )
    return record.model_copy(update={"columns": columns})


def test_a_missing_column_refreshes_the_schema_and_tries_once_more(
    monkeypatch: pytest.MonkeyPatch,
):
    store, database = SqliteStateStore(None), Database(GONE)
    refresher = Refresher(store)
    pipeline, client = build(
        monkeypatch,
        COMPLETE,
        sql("select status from rental"),
        sql("select state from rental"),
        database=database,
        refresher=refresher,
        store=store,
    )
    answer = pipeline.ask("status of each rental", TODAY)
    assert isinstance(answer, Answer)
    assert refresher.asked == [frozenset({ref("rental")})]
    assert database.queries[-1].startswith("SELECT state FROM")
    assert "state text" in client.requests[-1][0].content
    trace = store.trace(answer.trace_id or "")
    assert trace is not None
    assert [span.name for span in trace.spans][-6:] == [
        "generate",
        "execute",
        "refresh",
        "generate",
        "execute",
        "result_checks",
    ]
    assert trace.spans[-5].error == "query_failed"


def test_the_refresh_happens_once(monkeypatch: pytest.MonkeyPatch):
    store = SqliteStateStore(None)
    replies = [COMPLETE, sql("select status from rental"), sql("select state from rental")]
    pipeline, _ = build(
        monkeypatch,
        *replies,
        database=Database(GONE, GONE),
        refresher=Refresher(store),
        store=store,
    )
    with pytest.raises(QueryFailed):
        pipeline.ask("status of each rental", TODAY)


def test_without_a_refresher_a_missing_column_is_raised(monkeypatch: pytest.MonkeyPatch):
    pipeline, _ = build(
        monkeypatch, COMPLETE, sql("select status from rental"), database=Database(GONE)
    )
    with pytest.raises(QueryFailed):
        pipeline.ask("status of each rental", TODAY)


def test_other_database_errors_do_not_refresh(monkeypatch: pytest.MonkeyPatch):
    store = SqliteStateStore(None)
    refresher = Refresher(store)
    failure = QueryFailed("division by zero", sqlstate="22012")
    pipeline, _ = build(
        monkeypatch,
        COMPLETE,
        sql("select status from rental"),
        database=Database(failure),
        refresher=refresher,
        store=store,
    )
    with pytest.raises(QueryFailed):
        pipeline.ask("status of each rental", TODAY)
    assert refresher.asked == []


def test_a_conversation_is_kept_in_the_store(monkeypatch: pytest.MonkeyPatch):
    rewritten = json.dumps({"standalone_question": "Status of rentals in May", "changed": True})
    store = SqliteStateStore(None)
    pipeline, client = build(
        monkeypatch,
        COMPLETE,
        sql("select status from rental"),
        rewritten,
        COMPLETE,
        sql("select status from rental"),
        store=store,
    )
    pipeline.ask("status of each rental", TODAY, conversation_id="c1")
    answer = pipeline.ask("and in May?", TODAY, conversation_id="c1")
    assert isinstance(answer, Answer)
    assert answer.standalone_question == "Status of rentals in May"
    assert "status of each rental" in client.requests[2][-1].content
    assert [turn.question for turn in store.turns("default", "c1", 10)] == [
        "status of each rental",
        "Status of rentals in May",
    ]
    assert store.turns("default", "other", 10) == []


def test_a_clarification_is_not_added_to_the_conversation(monkeypatch: pytest.MonkeyPatch):
    verdict = json.dumps({"status": "needs_clarification", "clarifying_question": "Which?"})
    store = SqliteStateStore(None)
    pipeline, _ = build(monkeypatch, verdict, store=store)
    assert isinstance(pipeline.ask("the best", TODAY, conversation_id="c1"), Clarification)
    assert store.turns("default", "c1", 10) == []


def test_history_and_a_conversation_id_are_not_mixed(monkeypatch: pytest.MonkeyPatch):
    pipeline, _ = build(monkeypatch)
    with pytest.raises(ConfigError):
        pipeline.ask("x", TODAY, history=[Turn(question="q", sql="select 1")], conversation_id="c")


def test_the_trace_names_every_stage_and_holds_no_rows(monkeypatch: pytest.MonkeyPatch):
    store = SqliteStateStore(None)
    pipeline, _ = build(monkeypatch, COMPLETE, sql("select status from rental"), store=store)
    answer = pipeline.ask("status of each rental", TODAY, caller="ana")
    assert isinstance(answer, Answer)
    trace = store.trace(answer.trace_id or "")
    assert trace is not None
    assert (trace.outcome, trace.caller) == ("answer", "ana")
    assert trace.standalone_question == "status of each rental"
    assert [span.name for span in trace.spans] == [
        "rewrite",
        "retrieve",
        "completeness",
        "generate",
        "execute",
        "result_checks",
    ]
    assert trace.spans[2].llm_calls == trace.spans[3].llm_calls == 1
    assert trace.spans[4].outputs == {"rows": 1, "truncated": False}
    assert ROW_VALUE not in trace.model_dump_json()


class WritableDatabase(Database):
    """Previews one affected row and records each write it is asked to run."""

    writes_enabled = True
    sample: dict[str, Any] = {"rental_id": "7"}  # noqa: RUF012

    def __init__(self) -> None:
        super().__init__()
        self.previewed: list[str] = []
        self.written: list[str] = []

    def preview_write(self, guarded: Any, context: Any, limits: Any) -> tuple[WritePreview, str]:
        self.previewed.append(guarded.sql)
        preview = WritePreview(
            affected_rows=1, sample_rows=(self.sample,), cascades=(), triggers=()
        )
        return preview, "ids-hash"

    def run_write(self, guarded: Any, context: Any, **options: Any) -> str:
        self.written.append(guarded.sql)
        options["before_commit"]("tx-1")
        return "tx-1"


CHANGE = "update rental set status = 'closed' where rental_id = '7'"


def test_a_change_is_proposed_and_not_run(monkeypatch: pytest.MonkeyPatch):
    store, database = SqliteStateStore(None), WritableDatabase()
    pipeline, client = build(
        monkeypatch, COMPLETE, sql(CHANGE), database=database, store=store, writes=True
    )
    proposal = pipeline.ask("close rental 7", TODAY, caller="ana")
    assert isinstance(proposal, WriteProposal)
    assert proposal.request.state == WriteState.PREVIEWED
    assert proposal.request.requested_by == "ana"
    assert proposal.request.preview.affected_rows == 1
    assert len(database.previewed) == 1
    assert database.written == database.queries == []
    assert "Changing data:" in client.requests[1][0].content
    trace = store.trace(proposal.trace_id or "")
    assert trace is not None
    assert trace.outcome == "write_proposal"
    assert trace.spans[-1].name == "propose"
    assert "sample_rows" not in trace.model_dump_json()
    assert set(trace.spans[-1].outputs) == {"write_request_id", "affected_rows"}


def test_an_approved_change_runs_once(monkeypatch: pytest.MonkeyPatch):
    store, database = SqliteStateStore(None), WritableDatabase()
    pipeline, _ = build(
        monkeypatch, COMPLETE, sql(CHANGE), database=database, store=store, writes=True
    )
    proposal = pipeline.ask("close rental 7", TODAY, caller="ana")
    assert isinstance(proposal, WriteProposal)
    request_id = proposal.request.id
    with pytest.raises(WriteConflict):
        pipeline.approve_write(request_id, "ana", "a hash for another statement")
    approved = pipeline.approve_write(request_id, "ana", proposal.request.sql_hash)
    assert approved.approval_kind == "self_confirmation"
    assert pipeline.execute_write(request_id, "ana").state == WriteState.EXECUTED
    assert pipeline.execute_write(request_id, "ana").state == WriteState.EXECUTED
    assert len(database.written) == 1


def test_a_change_to_a_hidden_table_is_not_proposed(monkeypatch: pytest.MonkeyPatch):
    database = WritableDatabase()
    hidden_change = sql("update staff set salary = '1' where staff_id = '2'")
    pipeline, _ = build(monkeypatch, COMPLETE, *[hidden_change] * 3, database=database, writes=True)
    with pytest.raises(GenerationFailed):
        pipeline.ask("raise salary 2", TODAY, allowed_tables=frozenset({ref("rental")}))
    assert database.previewed == []


def test_without_writes_a_change_is_never_offered_or_accepted(monkeypatch: pytest.MonkeyPatch):
    database = WritableDatabase()
    pipeline, client = build(monkeypatch, COMPLETE, *[sql(CHANGE)] * 3, database=database)
    with pytest.raises(GenerationFailed):
        pipeline.ask("close rental 7", TODAY)
    system = client.requests[1][0].content
    assert "Changing data:" not in system
    assert "asks to change data, fill in cannot_answer" in system
    assert database.previewed == database.written == []
    with pytest.raises(WritesDisabled):
        pipeline.approve_write("any", "ana", "hash")


def test_spans_name_the_model_and_prompts(monkeypatch: pytest.MonkeyPatch):
    store = SqliteStateStore(None)
    pipeline, _ = build(monkeypatch, COMPLETE, sql("select status from rental"), store=store)
    answer = pipeline.ask("status of each rental", TODAY)
    trace = store.trace(answer.trace_id or "")
    assert trace is not None
    spans = {span.name: span for span in trace.spans}
    assert spans["completeness"].prompts == ("completeness.v1",)
    assert spans["generate"].prompts == ("generate_system.v1", "generate_user.v1")
    assert spans["generate"].models
    assert spans["execute"].prompts == spans["execute"].models == ()


def test_log_lines_carry_the_trace_and_the_stage(monkeypatch: pytest.MonkeyPatch):
    records: list[logging.LogRecord] = []

    class Keep(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    handler = Keep()
    handler.addFilter(TraceFields())
    logging.getLogger("dbsay").addHandler(handler)
    logging.getLogger("dbsay").setLevel(logging.DEBUG)
    try:
        store = SqliteStateStore(None)
        pipeline, _ = build(
            monkeypatch,
            COMPLETE,
            sql("select wrong from rental"),
            sql("select status from rental"),
            store=store,
        )
        answer = pipeline.ask("status of each rental", TODAY)
    finally:
        logging.getLogger("dbsay").removeHandler(handler)
    retry = next(record for record in records if record.getMessage() == "unusable answer")
    assert retry.trace_id == answer.trace_id  # type: ignore[attr-defined]
    assert retry.connection_id == "default"  # type: ignore[attr-defined]
    assert retry.stage == "generate"  # type: ignore[attr-defined]


PLANTED_PASSWORD = "planted-password-4711"  # noqa: S105  a value to search for
PLANTED_KEY = "planted-api-key-4711"  # gitleaks:allow
PERSONAL = "mary.smith@example.com"


class LeakyDatabase(WritableDatabase):
    sample = {"rental_id": "7", "email": PERSONAL}  # noqa: RUF012


def test_no_secret_or_row_reaches_logs_traces_or_repr(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """LLD 17: a full fake run, then a search of everything it logged and stored for secrets."""
    caplog.set_level(logging.DEBUG, logger="dbsay")
    config = DbSayConfig(
        read_dsn=SecretStr(f"postgresql://dbsay_read:{PLANTED_PASSWORD}@db.example/pagila"),
        write_dsn=SecretStr(f"postgresql://dbsay_write:{PLANTED_PASSWORD}@db.example/pagila"),
        llm=LLMConfig(base_url="https://llm.example/v1", api_key=SecretStr(PLANTED_KEY), model="m"),
    )
    store, database = SqliteStateStore(None), LeakyDatabase()
    database.errors = [QueryFailed(f"connection to {config.read_dsn.get_secret_value()} lost")]
    replies = [
        *(COMPLETE, sql("select wrong from rental"), sql("select status from rental")),
        *(COMPLETE, sql("select status from rental")),
        *(COMPLETE, sql(CHANGE)),
    ]
    pipeline, _ = build(monkeypatch, *replies, database=database, store=store, writes=True)
    with pytest.raises(QueryFailed):
        pipeline.ask("status of each rental", TODAY)
    pipeline.ask("status of each rental", TODAY)
    pipeline.ask("close rental 7", TODAY)

    traces = store.latest_traces("default", 10)
    assert [trace.outcome for trace in traces] == ["write_proposal", "answer", "query_failed"]
    logged = caplog.text + "".join(str(vars(record)) for record in caplog.records)
    seen = logged + "".join(trace.model_dump_json() for trace in traces)
    seen += repr(config) + str(config) + repr(config.llm)
    for secret in (PLANTED_PASSWORD, PLANTED_KEY, PERSONAL, ROW_VALUE):
        assert secret not in seen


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


ABOUT = json.dumps(
    {
        "about_structure": True,
        "answer": "Rentals and the people who handle them.",
        "tables": ["PUBLIC.rental", "public.staff", "public.made_up", "public.rental"],
        "follow_ups": ["How many rentals are there?", " ", "a", "b", "c"],
    }
)
ABOUT_DATA = json.dumps({"about_structure": False})


def test_a_question_about_the_structure_is_answered_without_a_query(
    monkeypatch: pytest.MonkeyPatch,
):
    store = SqliteStateStore(None)
    pipeline, client = build(monkeypatch, ABOUT, store=store, database=SimpleNamespace())
    answer = pipeline.ask("Give me an overview of the rental table", TODAY, conversation_id="c1")
    assert isinstance(answer, SchemaAnswer)
    assert answer.tables == (ref("rental"), ref("staff"))
    assert answer.follow_ups == ("How many rentals are there?", "a", "b")
    assert len(client.requests) == 1
    trace = store.trace(answer.trace_id or "")
    assert trace is not None
    assert (trace.outcome, [span.name for span in trace.spans][-1]) == (
        "schema_answer",
        "structure",
    )


def test_a_follow_up_moves_on_from_the_structure_to_the_data(monkeypatch: pytest.MonkeyPatch):
    rewritten = json.dumps({"standalone_question": "How many rentals are there?", "changed": True})
    replies = (ABOUT, rewritten, COMPLETE, sql("select count(*) from rental"))
    pipeline, client = build(monkeypatch, *replies, store=SqliteStateStore(None))
    pipeline.ask("what is in the rental table?", TODAY, conversation_id="c1")
    answer = pipeline.ask("how many are there?", TODAY, conversation_id="c1")
    assert isinstance(answer, Answer)
    rewrite = client.requests[1][-1].content
    assert "what is in the rental table?" in rewrite
    assert "about the tables themselves" in rewrite


def test_a_question_that_only_names_a_table_goes_on_as_a_data_question(
    monkeypatch: pytest.MonkeyPatch,
):
    pipeline, client = build(monkeypatch, ABOUT_DATA, COMPLETE, sql("select status from rental"))
    assert isinstance(pipeline.ask("rows in the rental table", TODAY), Answer)
    assert len(client.requests) == 3


def test_a_hidden_table_reaches_neither_the_prompt_nor_the_answer(
    monkeypatch: pytest.MonkeyPatch,
):
    pipeline, client = build(monkeypatch, ABOUT)
    answer = pipeline.ask("describe the tables", TODAY, allowed_tables=frozenset({ref("rental")}))
    assert isinstance(answer, SchemaAnswer)
    assert answer.tables == (ref("rental"),)
    assert "staff" not in everything_sent(client)


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Give me an overview of the database", True),
        ("how are customer and payment connected?", True),
        ("What data do you have?", True),
        ("How many films are in each category?", False),
        ("Which staff member had the highest sales in May?", False),
    ],
)
def test_only_words_about_the_structure_cost_a_model_call(question: str, expected: bool):
    assert may_be_about_structure(question) is expected
