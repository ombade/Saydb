"""Smoke tests for the dbsay command, with a stub client."""

import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from dbsay.cli import app
from dbsay.errors import ConnectionFailed, GenerationFailed
from dbsay.jobs.base import JobStatus
from dbsay.observability.trace import Trace
from dbsay.types import Answer, Clarification, Refusal, WriteProposal
from typer.testing import CliRunner

pytestmark = pytest.mark.unit

NOW = datetime(2026, 12, 22, tzinfo=UTC)
runner = CliRunner()


def answer(question: str) -> Answer:
    return Answer(
        question=question,
        rewritten_question=question,
        sql="select count(*) as films from film",
        explanation="Counts the films.",
        assumptions=("all stores",),
        columns=("films",),
        rows=((1000,),),
        truncated=False,
        trace_id="t-1",
    )


PROPOSAL = WriteProposal(
    write_request_id="w-1",
    sql="UPDATE rental SET status = 'closed' WHERE rental_id = 7",
    sql_hash="h",
    explanation="Closes rental 7.",
    affected_rows=1,
    sample_rows=({"rental_id": 7},),
    expires_at=NOW,
    trace_id="t-3",
)


class Stub:
    """Stands in for DbSay and records what the command asked of it."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.replies: dict[str, Any] = {
            "how many films?": answer("how many films?"),
            "best store?": Clarification(
                question="best store?",
                clarifying_question="Best by what?",
                options=("money", "rentals"),
                reason="incomplete",
                trace_id="t-2",
            ),
            "weather?": Refusal(question="weather?", reason="no weather data", trace_id="t-4"),
            "close rental 7": PROPOSAL,
        }

    def __enter__(self) -> "Stub":
        return self

    def __exit__(self, *_: object) -> None:
        self.calls.append(("close", None))

    def ingest(self, **options: Any) -> JobStatus:
        options["confirm"]("2 tables, 1 model call")
        self.calls.append(("ingest", None))
        return JobStatus(
            id="j",
            connection_id="c",
            kind="ingest",
            state="done",
            message="2 chunks embedded",
            created_at=NOW,
            updated_at=NOW,
        )

    def ask(self, question: str, **options: Any) -> Any:
        self.calls.append(("ask", (question, options["conversation_id"])))
        reply = self.replies[question]
        if isinstance(reply, Exception):
            raise reply
        return reply

    def approve(self, request_id: str, sql_hash: str, approved_by: str) -> None:
        self.calls.append(("approve", request_id))

    def reject(self, request_id: str, rejected_by: str) -> None:
        self.calls.append(("reject", request_id))

    def execute_write(self, request_id: str, executed_by: str) -> Any:
        self.calls.append(("execute", request_id))
        return type("Request", (), {"state": "executed"})()

    def trace(self, trace_id: str) -> Trace | None:
        if trace_id != "t-1":
            return None
        return Trace(
            id="t-1",
            connection_id="c",
            created_at=NOW,
            caller="cli",
            question="how many films?",
            outcome="answer",
        )


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch) -> Stub:
    client = Stub()
    monkeypatch.setattr("dbsay.cli.DbSay.connect", lambda **_: client)
    return client


def test_init_writes_a_private_settings_file(tmp_path: Path):
    path = tmp_path / "dbsay.toml"
    typed = "postgresql://r:pw@db/pagila\n\nhttps://llm.example/v1\nbig\n"  # gitleaks:allow
    result = runner.invoke(app, ["init", "--path", str(path)], input=typed)
    assert result.exit_code == 0, result.output
    text = path.read_text()
    assert 'read_dsn = "postgresql://r:pw@db/pagila"' in text  # gitleaks:allow
    assert "write_dsn" not in text
    assert 'model = "big"' in text
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "pw" not in result.output  # the prompt hides what is typed
    again = runner.invoke(app, ["init", "--path", str(path)], input=typed)
    assert again.exit_code != 0


def test_ingest(stub: Stub):
    result = runner.invoke(app, ["ingest", "--yes"])
    assert result.exit_code == 0, result.output
    assert "done: 2 chunks embedded" in result.output
    assert ("ingest", None) in stub.calls


def test_ask_one_question(stub: Stub):
    result = runner.invoke(app, ["ask", "how many films?"])
    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[:5] == [
        "select count(*) as films from film",
        "Counts the films.",
        "Assumed: all stores",
        "films",
        "1000",
    ]
    assert "(trace t-1)" in result.output


def test_a_conversation_keeps_one_id_and_shows_each_kind(stub: Stub):
    typed = "best store?\nweather?\nclose rental 7\ny\n\n"
    result = runner.invoke(app, ["ask"], input=typed)
    assert result.exit_code == 0, result.output
    assert "Best by what?\n  - money\n  - rentals" in result.output
    assert "Can't answer: no weather data" in result.output
    assert "Changes 1 rows." in result.output
    assert "Done: executed" in result.output
    conversations = {call[1][1] for call in stub.calls if call[0] == "ask"}
    assert len(conversations) == 1
    assert None not in conversations
    assert ("approve", "w-1") in stub.calls
    assert ("execute", "w-1") in stub.calls


def test_a_declined_change_is_rejected(stub: Stub):
    result = runner.invoke(app, ["ask", "close rental 7"], input="n\n")
    assert "Rejected; nothing changed." in result.output
    assert ("reject", "w-1") in stub.calls
    assert ("execute", "w-1") not in stub.calls


def test_an_error_is_shown_with_its_hint(stub: Stub):
    stub.replies["how many films?"] = GenerationFailed("no usable query", hint="Ask another way.")
    result = runner.invoke(app, ["ask", "how many films?"])
    assert "generation_failed: no usable query" in result.output
    assert "Ask another way." in result.output


def test_a_failed_connection_exits_with_one(monkeypatch: pytest.MonkeyPatch):
    def refuse(**_: object) -> None:
        raise ConnectionFailed("could not connect to db.example", hint="Check the host.")

    monkeypatch.setattr("dbsay.cli.DbSay.connect", refuse)
    result = runner.invoke(app, ["ask", "how many films?"])
    assert result.exit_code == 1
    assert "connection_failed: could not connect to db.example" in result.output


def test_trace(stub: Stub):
    assert "trace t-1  answer  caller=cli" in runner.invoke(app, ["trace", "t-1"]).output
    missing = runner.invoke(app, ["trace", "t-9"])
    assert missing.exit_code == 1


def test_eval_run_picks_the_system_and_writes_the_report(monkeypatch: pytest.MonkeyPatch):
    seen: dict[str, Any] = {}

    def load_system(name: str, options: Any) -> Any:
        seen["system"] = name
        return type("Loaded", (), {"ask": None, "info": None})()

    def run(ask: Any, dataset: Any, k: int, limit: int | None, info: Any, subset: Any) -> str:
        seen["k"], seen["limit"], seen["subset"] = k, limit, subset
        return "report"

    monkeypatch.setattr("dbsay.evals.dataset.load_dataset", lambda name: name)
    monkeypatch.setattr("dbsay.evals.dataset.load_subset", lambda name, subset: name)
    monkeypatch.setattr("dbsay.evals.systems.load_system", load_system)
    monkeypatch.setattr("dbsay.evals.runner.run", run)
    monkeypatch.setattr("dbsay.evals.report.to_markdown", lambda report: "# summary")
    monkeypatch.setattr("dbsay.evals.report.write_report", lambda report: ["evals/reports/x.json"])
    result = runner.invoke(
        app, ["eval", "run", "--dataset", "pagila", "--no-tools", "--limit", "10"]
    )
    assert result.exit_code == 0, result.output
    assert seen == {
        "system": "dbsay.evals.ours:without_tools",
        "k": 3,
        "limit": 10,
        "subset": None,
    }
    assert "# summary" in result.output
    assert "Wrote evals/reports/x.json" in result.output
    smoke = runner.invoke(app, ["eval", "run", "--dataset", "pagila", "--subset", "smoke"])
    assert smoke.exit_code == 0, smoke.output
    assert seen["subset"] == "smoke"
