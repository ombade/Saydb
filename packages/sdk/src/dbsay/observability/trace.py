"""What happened while a question was answered (LLD 17)."""

from datetime import datetime
from typing import Any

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
