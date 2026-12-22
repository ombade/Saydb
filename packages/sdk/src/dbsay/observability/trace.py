"""What happened while a question was answered (LLD 17)."""

import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any, Protocol, TextIO

from pydantic import Field

from dbsay.models import Frozen
from dbsay.observability.logging import log_fields


class Span(Frozen):
    """One stage. `inputs` and `outputs` are short and scrubbed, and never hold result rows."""

    name: str
    started_at: datetime
    duration_ms: float
    inputs: dict[str, Any] = Field(default_factory=dict)
    outputs: dict[str, Any] = Field(default_factory=dict)
    prompts: tuple[str, ...] = ()
    models: tuple[str, ...] = ()
    llm_calls: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    error: str | None = None


class Trace(Frozen):
    id: str
    connection_id: str
    created_at: datetime
    caller: str
    question: str
    standalone_question: str | None = None
    outcome: str = "unfinished"  # the kind of result, or the code of the error
    spans: tuple[Span, ...] = ()
    feedback: bool | None = None  # the asker's verdict: True correct, False wrong


MAX_FIELD_CHARACTERS = 4_000  # LLD 17: inputs and outputs are cut to about 4 KB

# Names, counts, flags and SQL. Nothing richer, so a row can't slip in as an object.
TraceValue = str | int | float | bool | None | list[str]


class Usage(Protocol):
    """What a question has used so far. QuestionBudget has these."""

    llm_calls: int
    tool_calls: int
    input_tokens: int
    output_tokens: int


class TraceRecorder:
    """Collects the spans of one question, in the order the stages ran.

    `on_span` sees each stage that finished without an error, as it finishes; a server uses it
    to stream progress. It runs on the pipeline's thread, so it must be quick and not raise.

    Only pass values that may be stored: no result rows, no unscrubbed errors. Strings are cut.
    """

    def __init__(
        self,
        usage: Usage,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        timer: Callable[[], float] = time.perf_counter,
        on_span: Callable[[Span], None] | None = None,
    ) -> None:
        self._usage = usage
        self._on_span = on_span
        self._clock = clock
        self._timer = timer
        self._spans: list[Span] = []
        self._open: list[tuple[dict[str, None], dict[str, None]]] = []  # prompts, models

    def record_call(self, model: str, prompts: tuple[str, ...]) -> None:
        """Note a model call in the span that is open, if any."""
        if self._open:
            open_prompts, open_models = self._open[-1]
            open_prompts.update(dict.fromkeys(prompts))
            if model:
                open_models[model] = None

    @property
    def spans(self) -> tuple[Span, ...]:
        return tuple(self._spans)

    def output(self, stage: str, name: str) -> TraceValue:
        """Return an output of the latest span of that stage, or None."""
        for span in reversed(self._spans):
            if span.name == stage:
                return span.outputs.get(name)
        return None

    @contextmanager
    def span(self, name: str, **inputs: TraceValue) -> Iterator[dict[str, TraceValue]]:
        """Time a stage. Fill the yielded dict with its outputs. An error is recorded by code."""
        usage = self._usage
        before = (usage.llm_calls, usage.tool_calls, usage.input_tokens, usage.output_tokens)
        started_at, start = self._clock(), self._timer()
        outputs: dict[str, TraceValue] = {}
        error: str | None = None
        calls: tuple[dict[str, None], dict[str, None]] = ({}, {})
        self._open.append(calls)
        try:
            with log_fields(stage=name):
                yield outputs
        except Exception as raised:
            # Only the code: the message of a database error may hold values.
            error = getattr(raised, "code", type(raised).__name__)
            raise
        finally:
            self._open.pop()
            self._spans.append(
                Span(
                    name=name,
                    started_at=started_at,
                    duration_ms=(self._timer() - start) * 1000,
                    inputs=_cut(inputs),
                    outputs=_cut(outputs),
                    prompts=tuple(calls[0]),
                    models=tuple(calls[1]),
                    llm_calls=usage.llm_calls - before[0],
                    tool_calls=usage.tool_calls - before[1],
                    input_tokens=usage.input_tokens - before[2],
                    output_tokens=usage.output_tokens - before[3],
                    error=error,
                )
            )
            if self._on_span is not None and error is None:
                self._on_span(self._spans[-1])


def _cut(values: dict[str, TraceValue]) -> dict[str, TraceValue]:
    return {
        key: [_cut_text(item) for item in value] if isinstance(value, list) else _cut_text(value)
        for key, value in values.items()
    }


def _cut_text[Value](value: Value) -> Value | str:
    if isinstance(value, str) and len(value) > MAX_FIELD_CHARACTERS:
        return value[:MAX_FIELD_CHARACTERS] + "..."
    return value


def format_trace(trace: Trace) -> str:
    """The trace as an indented tree, one line per span, for a terminal or a notebook."""
    head = f"trace {trace.id}  {trace.outcome}  caller={trace.caller}"
    lines = [head, f"  question: {trace.question}"]
    if trace.standalone_question and trace.standalone_question != trace.question:
        lines.append(f"  standalone: {trace.standalone_question}")
    if trace.feedback is not None:
        lines.append(f"  feedback: {'correct' if trace.feedback else 'wrong'}")
    for span in trace.spans:
        cost = f"{span.llm_calls} calls, {span.input_tokens}+{span.output_tokens} tokens"
        error = f"  error={span.error}" if span.error else ""
        lines.append(f"  - {span.name}  {span.duration_ms:.0f} ms  {cost}{error}")
        if span.models or span.prompts:
            lines.append(
                f"      model: {', '.join(span.models)}  prompts: {', '.join(span.prompts)}"
            )
        lines += [f"      {key}: {value}" for key, value in {**span.inputs, **span.outputs}.items()]
    return "\n".join(lines)


def print_trace(trace: Trace, stream: TextIO | None = None) -> None:
    """Write format_trace() to `stream`, standard output by default."""
    (stream or sys.stdout).write(format_trace(trace) + "\n")
