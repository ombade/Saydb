"""Spans: timed, charged with the calls made inside them, cut to size, errors by code only."""

import io
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from dbsay.errors import QueryFailed
from dbsay.observability.trace import (
    MAX_FIELD_CHARACTERS,
    Span,
    Trace,
    TraceRecorder,
    format_trace,
    print_trace,
)

pytestmark = pytest.mark.unit


def usage() -> SimpleNamespace:
    return SimpleNamespace(llm_calls=2, tool_calls=0, input_tokens=100, output_tokens=10)


def test_a_span_counts_only_what_happened_inside_it():
    spent = usage()
    recorder = TraceRecorder(spent)
    with recorder.span("generate", attempt=1) as outputs:
        spent.llm_calls += 1
        spent.input_tokens += 50
        outputs["sql"] = "select 1"
    (span,) = recorder.spans
    assert (span.name, span.inputs, span.outputs) == (
        "generate",
        {"attempt": 1},
        {"sql": "select 1"},
    )
    assert (span.llm_calls, span.input_tokens, span.output_tokens) == (1, 50, 0)
    assert recorder.output("generate", "sql") == "select 1"
    assert recorder.output("execute", "rows") is None


def test_long_text_is_cut():
    recorder = TraceRecorder(usage())
    with recorder.span("generate") as outputs:
        outputs["sql"] = "x" * (MAX_FIELD_CHARACTERS * 2)
        outputs["tables"] = ["y" * (MAX_FIELD_CHARACTERS + 1)]
    span = recorder.spans[0]
    assert span.outputs["sql"] == "x" * MAX_FIELD_CHARACTERS + "..."
    assert span.outputs["tables"] == ["y" * MAX_FIELD_CHARACTERS + "..."]


def test_an_error_is_kept_by_its_code_and_raised():
    recorder = TraceRecorder(usage())
    with pytest.raises(QueryFailed), recorder.span("execute"):
        raise QueryFailed("value 'Mary Smith' is too long", sqlstate="22001")
    with pytest.raises(KeyError), recorder.span("retrieve"):
        raise KeyError("x")
    assert [span.error for span in recorder.spans] == ["query_failed", "KeyError"]
    assert "Mary" not in recorder.spans[0].model_dump_json()


def test_calls_are_noted_in_the_open_span_only():
    recorder = TraceRecorder(usage())
    recorder.record_call("m", ("lost.v1",))
    with recorder.span("generate"):
        recorder.record_call("big", ("generate_system.v1", "generate_user.v1"))
        recorder.record_call("big", ("generate_system.v1",))
    with recorder.span("execute"):
        pass
    generate, execute = recorder.spans
    assert (generate.models, generate.prompts) == (
        ("big",),
        ("generate_system.v1", "generate_user.v1"),
    )
    assert execute.models == execute.prompts == ()


def test_a_trace_prints_as_a_tree():
    started = datetime(2026, 12, 22, tzinfo=UTC)
    trace = Trace(
        id="t1",
        connection_id="pagila",
        created_at=started,
        caller="ana",
        question="and in May?",
        standalone_question="Rentals in May 2022",
        outcome="answer",
        feedback=True,
        spans=(
            Span(
                name="generate",
                started_at=started,
                duration_ms=812.4,
                llm_calls=1,
                input_tokens=900,
                output_tokens=60,
                prompts=("generate_system.v1",),
                models=("gpt-oss-120b",),
                outputs={"sql": "select count(*) from rental"},
            ),
            Span(name="execute", started_at=started, duration_ms=3, error="query_timeout"),
        ),
    )
    assert format_trace(trace).splitlines() == [
        "trace t1  answer  caller=ana",
        "  question: and in May?",
        "  standalone: Rentals in May 2022",
        "  feedback: correct",
        "  - generate  812 ms  1 calls, 900+60 tokens",
        "      model: gpt-oss-120b  prompts: generate_system.v1",
        "      sql: select count(*) from rental",
        "  - execute  3 ms  0 calls, 0+0 tokens  error=query_timeout",
    ]
    stream = io.StringIO()
    print_trace(trace, stream)
    assert stream.getvalue() == format_trace(trace) + "\n"
