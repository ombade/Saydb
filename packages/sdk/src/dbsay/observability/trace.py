"""What happened while a question was answered (LLD 17)."""

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any, Protocol

from pydantic import Field

from dbsay.models import Frozen


class Span(Frozen):
    """One stage. `inputs` and `outputs` are short and scrubbed, and never hold result rows."""

    name: str
    started_at: datetime
    duration_ms: float
    inputs: dict[str, Any] = Field(default_factory=dict)
    outputs: dict[str, Any] = Field(default_factory=dict)
    prompts: tuple[str, ...] = ()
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

    Only pass values that may be stored: no result rows, no unscrubbed errors. Strings are cut.
    """

    def __init__(
        self,
        usage: Usage,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        timer: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._usage = usage
        self._clock = clock
        self._timer = timer
        self._spans: list[Span] = []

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
        try:
            yield outputs
        except Exception as raised:
            # Only the code: the message of a database error may hold values.
            error = getattr(raised, "code", type(raised).__name__)
            raise
        finally:
            self._spans.append(
                Span(
                    name=name,
                    started_at=started_at,
                    duration_ms=(self._timer() - start) * 1000,
                    inputs=_cut(inputs),
                    outputs=_cut(outputs),
                    llm_calls=usage.llm_calls - before[0],
                    tool_calls=usage.tool_calls - before[1],
                    input_tokens=usage.input_tokens - before[2],
                    output_tokens=usage.output_tokens - before[3],
                    error=error,
                )
            )


def _cut(values: dict[str, TraceValue]) -> dict[str, TraceValue]:
    return {
        key: [_cut_text(item) for item in value] if isinstance(value, list) else _cut_text(value)
        for key, value in values.items()
    }


def _cut_text[Value](value: Value) -> Value | str:
    if isinstance(value, str) and len(value) > MAX_FIELD_CHARACTERS:
        return value[:MAX_FIELD_CHARACTERS] + "..."
    return value
