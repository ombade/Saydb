"""The public client, with a fake database, model and embedder."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest
from dbsay import (
    Answer,
    Clarification,
    DbSay,
    DbSayConfig,
    GlossaryTerm,
    LLMConfig,
    Refusal,
    VerifiedQuery,
    WriteProposal,
)
from dbsay.adapters.base import ConnectionInfo, ReadResult
from dbsay.adapters.sql.privileges import PrivilegeReport
from dbsay.config import IngestionConfig
from dbsay.dashboards import DashboardPlan, Form, FormAnswer
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.errors import IngestionIncomplete, InsecureCredentials, QueryFailed, WritesDisabled
from dbsay.llm import FakeLLMClient
from dbsay.models import RawColumn, RawTable, TableRef
from dbsay.retrieval.hybrid import Retriever
from dbsay.store.sqlite import SqliteStateStore
from dbsay.writes.models import WritePreview, WriteState
from pydantic import SecretStr

pytestmark = pytest.mark.unit

TODAY = date(2022, 8, 24)
COMPLETE = json.dumps({"status": "complete", "assumptions": []})
ROW = ("OPEN",)


def sql(text: str) -> str:
    return json.dumps({"sql": text, "explanation": "Counts them.", "assumptions": []})


def table(name: str, *columns: str) -> RawTable:
    return RawTable(
        ref=TableRef(schema="public", name=name),
        kind="table",
        columns=tuple(RawColumn(name=c, data_type="text", nullable=True) for c in columns),
        primary_key=columns[:1],
        row_estimate=10,
    )


class Database:
    """Two tables; reads return one row; writes are recorded."""

    dialect = "postgres"

    def __init__(self, writes: bool = False) -> None:
        self.writes_enabled = writes
        self.tables = [table("rental", "rental_id", "status"), table("staff", "staff_id", "salary")]
        self.read_errors: list[QueryFailed] = []
        self.written: list[str] = []
        self.closed = False

    def check_connection(self) -> ConnectionInfo:
        return ConnectionInfo("postgres", "16", "pagila", "dbsay_read", "public")

    def check_privileges(self, schemas: list[str] | None = None) -> PrivilegeReport:
        return PrivilegeReport(user="dbsay_read", reasons=(), fix_script=None)

    @contextmanager
    def source(self, schemas: list[str] | None = None) -> Iterator[Any]:
        values = SimpleNamespace(
            first_values=lambda *_: [], distinct_values=lambda *_: None, estimate=lambda *_: None
        )
        yield SimpleNamespace(tables=lambda: list(self.tables), values=values, overlaps=None)

    def run_read(self, guarded: Any, limits: Any = None) -> ReadResult:
        if self.read_errors:
            raise self.read_errors.pop(0)
        return ReadResult(("status",), [ROW], False, 1.0)

    def preview_write(self, guarded: Any, context: Any, limits: Any) -> tuple[WritePreview, str]:
        preview = WritePreview(
            affected_rows=1, sample_rows=({"rental_id": "7"},), cascades=(), triggers=()
        )
        return preview, "ids"

    def run_write(self, guarded: Any, context: Any, **options: Any) -> str:
        self.written.append(guarded.sql)
        options["before_commit"]("tx-1")
        return "tx-1"

    def close(self) -> None:
        self.closed = True


def config(writes: bool = False) -> DbSayConfig:
    return DbSayConfig(
        read_dsn=SecretStr("postgresql://dbsay_read:x@db.example/pagila"),  # gitleaks:allow
        write_dsn=SecretStr("postgresql://dbsay_write:x@db.example/pagila")
        if writes
        else None,  # gitleaks:allow
        llm=LLMConfig(base_url="https://llm.example/v1", api_key=SecretStr("k"), model="big"),
        ingestion=IngestionConfig(describe_tables=False),
    )


@pytest.fixture(autouse=True)
def no_value_sampling(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "dbsay.ingestion.pipeline.profile_columns",
        lambda raw, *_, **__: {
            c.name: SimpleNamespace(pii="none", distinct=None) for c in raw.columns
        },
    )


def client(writes: bool = False, database: Database | None = None) -> DbSay:
    database = database or Database(writes)
    return DbSay(
        config(writes),
        database,  # type: ignore[arg-type]
        database.check_connection(),
        llm=FakeLLMClient([]),
        embedder=FakeEmbedder(),
        store=SqliteStateStore(None),
    )


def test_ask_waits_for_ingestion_and_then_answers():
    db = client()
    with pytest.raises(IngestionIncomplete):
        db.ask("status of rentals", as_of=TODAY)
    status = db.ingest()
    assert status.state == "done"
    assert "chunks embedded" in status.message
    db._llm = FakeLLMClient([COMPLETE, submit("select status from rental")])
    db._session = None
    answer = db.ask("status of rentals", as_of=TODAY)
    assert isinstance(answer, Answer)
    assert answer.sql == "select status from rental"
    assert (answer.columns, answer.rows, answer.truncated) == (("status",), (ROW,), False)
    assert "OPEN" not in repr(answer)
    trace = db.trace(answer.trace_id)
    assert trace is not None
    assert trace.outcome == "answer"


def submit(text: str) -> Any:
    from dbsay.llm import LLMResponse, ToolCall

    arguments = json.dumps({"sql": text, "explanation": "Counts them.", "assumptions": []})
    return LLMResponse(tool_calls=(ToolCall(id="c1", name="submit_sql", arguments=arguments),))


def ready(*replies: Any, writes: bool = False, database: Database | None = None) -> DbSay:
    """A client that has ingested, with the model replies for the questions after that."""
    db = client(writes=writes, database=database)
    db.ingest()
    db._llm = FakeLLMClient(list(replies))
    db._session = None
    return db


def test_each_stage_is_reported_as_it_finishes():
    db = ready(COMPLETE, submit("select status from rental"))
    stages: list[str] = []

    answer = db.ask(
        "status of rentals",
        as_of=TODAY,
        on_step=lambda span: stages.append(span.name),
        trace_id="0193f000-trace",
    )

    assert stages[:2] == ["rewrite", "retrieve"]
    assert stages.index("generate") < stages.index("execute")
    assert answer.trace_id == "0193f000-trace"


def test_a_server_names_the_connection_in_the_store():
    database = Database(False)
    store = SqliteStateStore(None)
    db = DbSay(
        config(),
        database,  # type: ignore[arg-type]
        database.check_connection(),
        llm=FakeLLMClient([]),
        embedder=FakeEmbedder(),
        store=store,
        connection_name="0b6c2f0e-pagila",
    )

    db.ingest()

    assert store.active_version("0b6c2f0e-pagila") is not None


def test_clarification_and_refusal_are_public_types():
    verdict = json.dumps({"status": "needs_clarification", "clarifying_question": "Which store?"})
    db = ready(verdict)
    asked = db.ask("rentals of the store", as_of=TODAY)
    assert isinstance(asked, Clarification)
    assert (asked.question, asked.clarifying_question) == ("rentals of the store", "Which store?")
    from dbsay.llm import LLMResponse, ToolCall

    give_up = LLMResponse(
        tool_calls=(ToolCall(id="c", name="cannot_answer", arguments='{"reason": "no weather"}'),)
    )
    refused = ready(COMPLETE, give_up).ask("weather?", as_of=TODAY)
    assert isinstance(refused, Refusal)
    assert refused.reason == "no weather"


def test_a_write_is_proposed_approved_and_run_once():
    database = Database(writes=True)
    change = "update rental set status = 'closed' where rental_id = '7'"
    db = ready(COMPLETE, submit(change), writes=True, database=database)
    proposal = db.ask("close rental 7", as_of=TODAY, caller="ana")
    assert isinstance(proposal, WriteProposal)
    assert proposal.affected_rows == 1
    assert database.written == []
    db.approve(proposal.write_request_id, proposal.sql_hash, approved_by="ana")
    assert db.execute_write(proposal.write_request_id, "ana").state == WriteState.EXECUTED
    db.execute_write(proposal.write_request_id, "ana")
    assert len(database.written) == 1


def test_writes_are_off_without_a_write_connection_string():
    db = ready()
    with pytest.raises(WritesDisabled):
        db.approve("any", "hash")


def test_glossary_verified_queries_and_feedback():
    db = ready(COMPLETE, submit("select count(*) from rental"))
    term = GlossaryTerm(
        term="Open rental", definition="Not returned.", sql_hint="rental.status = 'OPEN'"
    )
    db.save_term(term)
    assert db.terms() == [term]
    db.remove_term("open rental")
    assert db.terms() == []
    saved = db.save_verified_query(
        VerifiedQuery(id="vq-1", question="How many rentals?", sql="select count(*) from rental")
    )
    assert db.verified_queries() == [saved]
    db.remove_verified_query("vq-1")
    answer = db.ask("How many rentals are there?", as_of=TODAY)
    assert isinstance(answer, Answer)
    db.feedback(answer.trace_id, correct=True)
    promoted = db.promote(answer.trace_id)
    assert promoted.source == "user_feedback"
    assert db.verified_queries() == [promoted]


def test_a_dropped_column_refreshes_the_schema_and_retries():
    database = Database()
    database.read_errors = [QueryFailed('column "status" does not exist', sqlstate="42703")]
    db = ready(
        COMPLETE,
        submit("select status from rental"),
        submit("select state from rental"),
        database=database,
    )
    database.tables[0] = table("rental", "rental_id", "state")
    answer = db.ask("status of rentals", as_of=TODAY)
    assert isinstance(answer, Answer)
    assert answer.sql == "select state from rental"


def test_connect_refuses_a_read_credential_that_can_write(monkeypatch: pytest.MonkeyPatch):
    database = Database()
    unsafe = PrivilegeReport(
        user="dbsay_read", reasons=("can UPDATE public.rental",), fix_script="create role ..."
    )
    database.check_privileges = lambda schemas=None: unsafe  # type: ignore[method-assign]
    monkeypatch.setattr("dbsay.client.open_adapter", lambda *_: database)
    with pytest.raises(InsecureCredentials) as raised:
        DbSay.connect(
            config(), llm=FakeLLMClient([]), embedder=FakeEmbedder(), store=SqliteStateStore(None)
        )
    assert raised.value.hint == "create role ..."
    assert database.closed
    allowed = config().model_copy(update={"allow_insecure_read_credentials": True})
    with DbSay.connect(
        allowed, llm=FakeLLMClient([]), embedder=FakeEmbedder(), store=SqliteStateStore(None)
    ) as db:
        assert repr(db) == "DbSay(postgres pagila as dbsay_read)"
    assert database.closed


def test_a_dashboard_is_asked_about_then_planned_with_traces():
    question = {"question": "Split by?", "options": ["Status", "Id"], "suggested": "Status"}
    chart = {
        "title": "Rentals by status",
        "kind": "bar",
        "sql": "select status, count(*) as rentals from rental group by status",
        "x": "status",
        "y": ["rentals"],
        "date_column": None,
    }
    replies = [
        json.dumps({"questions": [question]}),
        json.dumps({"title": "Rentals", "charts": [chart]}),
    ]
    database = Database()
    db = DbSay(
        config(),
        database,  # type: ignore[arg-type]
        database.check_connection(),
        llm=FakeLLMClient(replies),
        embedder=FakeEmbedder(),
        store=SqliteStateStore(None),
    )
    db.ingest()

    form = db.plan_dashboard("rental overview")
    assert isinstance(form, Form)
    answers = [FormAnswer(question=form.questions[0].question, answer="Status")]
    plan = db.plan_dashboard("rental overview", answers=answers, trace_id="t-2")

    assert isinstance(plan, DashboardPlan)
    assert plan.trace_id == "t-2"
    assert [item.title for item in plan.charts] == ["Rentals by status"]
    trace = db.trace("t-2")
    assert trace is not None
    assert trace.outcome == "dashboard_plan"
    assert [span.name for span in trace.spans] == ["retrieve", "dashboard_plan"]


def test_answers_add_tables_to_the_ones_the_request_finds(monkeypatch: pytest.MonkeyPatch):
    searched: list[str] = []
    retrieve = Retriever.retrieve

    def noting(self: Retriever, question: str, *rest: Any) -> Any:
        searched.append(question)
        return retrieve(self, question, *rest)

    monkeypatch.setattr(Retriever, "retrieve", noting)
    database = Database()
    chart = {"title": "All", "kind": "number", "y": ["n"], "date_column": None}
    plan = {"title": "T", "charts": [{**chart, "sql": "select count(*) as n from rental"}]}
    db = DbSay(
        config(),
        database,  # type: ignore[arg-type]
        database.check_connection(),
        llm=FakeLLMClient([json.dumps(plan)]),
        embedder=FakeEmbedder(),
        store=SqliteStateStore(None),
    )
    db.ingest()

    db.plan_dashboard("rentals", answers=[FormAnswer(question="By?", answer="Staff")])

    assert searched[0] == "rentals"
    assert "Staff" in searched[1]
    assert db._llm.requests[0][0].content.count("table public.") == 2  # type: ignore[attr-defined]
