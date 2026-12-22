"""Spans: timed, charged with the calls made inside them, cut to size, errors by code only."""

from types import SimpleNamespace

import pytest
from dbsay.errors import QueryFailed
from dbsay.observability.trace import MAX_FIELD_CHARACTERS, TraceRecorder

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
