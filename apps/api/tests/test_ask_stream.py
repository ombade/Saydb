"""The /ask event stream without a database: event order, errors, keep-alive and the time limit."""

import json
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from dbsay.errors import LLMUnavailable
from dbsay.observability.trace import Span
from dbsay.types import Answer, Clarification, Refusal, SchemaAnswer
from dbsay_api.connections.ask import Result, span_events, sse, stream_events

NOW = datetime(2026, 12, 22, tzinfo=UTC)


def span(name: str, **outputs: object) -> Span:
    return Span(name=name, started_at=NOW, duration_ms=1.0, outputs=outputs)


ANSWER = Answer(
    question="How many films are in each category?",
    rewritten_question="How many films are in each category?",
    sql="select c.name, count(*) from category c group by c.name",
    explanation="Counts films per category.",
    columns=("name", "films"),
    rows=(("Action", 64), ("Animation", Decimal("66"))),
    truncated=False,
    glossary_terms_used=("category",),
    trace_id="t1",
)


def parse(chunks: list[str]) -> list[tuple[str, object]]:
    events = []
    for chunk in chunks:
        if chunk.startswith(":"):
            continue
        name, data = chunk.strip().split("\n")
        events.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


def running(result: Result | Exception, delay_s: float = 0) -> Callable[..., Result]:
    def run(on_step: Callable[[Span], None]) -> Result:
        on_step(span("rewrite", standalone_question="How many films are in each category?"))
        on_step(span("retrieve", seeds=["public.category"], bridges=["public.film_category"]))
        on_step(span("completeness", status="complete"))
        on_step(span("generate", sql=ANSWER.sql, explanation=ANSWER.explanation))
        time.sleep(delay_s)
        if isinstance(result, Exception):
            raise result
        return result

    return run


def test_an_answer_streams_every_stage_in_order():
    closed: list[bool] = []

    events = parse(
        list(
            stream_events(running(ANSWER), {"trace_id": "t1"}, on_close=lambda: closed.append(True))
        )
    )

    assert [name for name, _ in events] == [
        "started",
        "rewritten",
        "retrieved",
        "sql",
        "rows",
        "warnings",
        "done",
    ]
    assert events[2][1] == {"tables": ["public.category", "public.film_category"]}
    assert events[4][1] == {
        "columns": ["name", "films"],
        "rows": [["Action", 64], ["Animation", "66"]],
        "truncated": False,
    }
    assert events[6][1] == {"assumptions": [], "glossary_terms": ["category"]}
    assert closed == [True]


def test_a_clarification_ends_the_stream():
    asked = Clarification(
        question="rentals of the store",
        clarifying_question="Which store?",
        options=("Store 1", "Store 2"),
        reason="incomplete",
        trace_id="t2",
    )

    events = parse(list(stream_events(running(asked), {"trace_id": "t2"})))

    assert events[-1][0] == "clarification"
    assert events[-1][1]["options"] == ["Store 1", "Store 2"]  # type: ignore[index]


def test_an_answer_about_the_schema_ends_the_stream():
    about = SchemaAnswer(
        question="what is in film?",
        rewritten_question="What is in the film table?",
        text="Films for rent.",
        tables=("public.film",),
        follow_ups=("How many films are there?",),
        trace_id="t1",
    )

    name, data = parse(list(stream_events(running(about), {})))[-1]

    assert name == "schema_answer"
    assert (data["text"], data["tables"]) == ("Films for rent.", ["public.film"])  # type: ignore[index]


def test_a_refusal_ends_the_stream():
    refused = Refusal(question="weather?", reason="no table holds weather", trace_id="t3")

    events = parse(list(stream_events(running(refused), {})))

    assert events[-1] == (
        "refusal",
        {"question": "weather?", "reason": "no table holds weather", "trace_id": "t3"},
    )


def test_an_sdk_error_keeps_its_code_and_message():
    failing = running(LLMUnavailable("the model provider is busy; try again in a minute"))

    events = parse(list(stream_events(failing, {})))

    assert events[-1] == (
        "error",
        {
            "code": "llm_unavailable",
            "message": "the model provider is busy; try again in a minute",
            "hint": None,
        },
    )


def test_an_unexpected_error_shows_no_text():
    planted = RuntimeError(
        "could not connect to postgresql://dbsay_read:hunter2@db/pagila"
    )  # gitleaks:allow

    events = parse(list(stream_events(running(planted), {})))

    assert events[-1][1] == {
        "code": "internal_error",
        "message": "something went wrong",
        "hint": None,
    }
    assert "hunter2" not in json.dumps(events)


def test_a_quiet_stream_sends_keep_alive_comments():
    chunks = list(stream_events(running(ANSWER, delay_s=0.3), {}, keepalive_s=0.1))

    assert any(chunk.startswith(": keep-alive") for chunk in chunks)
    assert parse(chunks)[-1][0] == "done"


def test_a_question_past_the_limit_ends_with_a_timeout():
    chunks = list(stream_events(running(ANSWER, delay_s=1), {}, keepalive_s=0.05, limit_s=0.2))

    assert parse(chunks)[-1][1]["code"] == "query_timeout"  # type: ignore[index]


@pytest.mark.parametrize("name", ["completeness", "execute", "result_checks", "propose"])
def test_other_stages_are_not_shown(name: str):
    assert span_events(span(name, sql="select 1")) == []


def test_an_event_is_one_data_line_even_with_newlines_in_it():
    assert sse("sql", {"sql": "select 1\nfrom film"}).count("\n") == 3


def test_a_client_that_leaves_stops_the_stream_and_the_question_still_finishes():
    finished = threading.Event()
    stream = stream_events(running(ANSWER, delay_s=0.2), {}, on_close=finished.set)

    first = next(stream)
    stream.close()  # what the server does when the client disconnects

    assert first.startswith("event: started")
    assert finished.wait(timeout=5)
