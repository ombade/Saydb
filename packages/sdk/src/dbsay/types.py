"""What the public client returns (LLD 7)."""

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from dbsay.models import Frozen

Check = Literal[
    "row_explosion", "truncated_without_order", "unseen_filter_value", "empty", "null_aggregates"
]


class ResultWarning(Frozen):
    """`blocking` means ask the user before showing the result. `options` are answers to offer."""

    check: Check
    message: str
    blocking: bool
    options: tuple[str, ...] = ()


class Answer(Frozen):
    """`rows` are left out of repr, because logs and error reports print it.

    `glossary_terms_used` are the terms the model was given for this question; whether the SQL
    follows each one is not checked.
    """

    kind: Literal["answer"] = "answer"
    question: str
    rewritten_question: str
    sql: str
    explanation: str
    assumptions: tuple[str, ...] = ()
    glossary_terms_used: tuple[str, ...] = ()
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...] = Field(repr=False)
    truncated: bool
    warnings: tuple[ResultWarning, ...] = ()
    trace_id: str


class SchemaAnswer(Frozen):
    """An answer about the database itself, written from the stored schema. No query ran.

    `tables` are the ones it is about, `follow_ups` questions to go on with.
    """

    kind: Literal["schema_answer"] = "schema_answer"
    question: str
    rewritten_question: str
    text: str
    tables: tuple[str, ...] = ()
    follow_ups: tuple[str, ...] = ()
    trace_id: str


class Clarification(Frozen):
    """dbsay needs an answer from the user before it can go on.

    `sql` is set if a query ran and its result looked wrong.
    """

    kind: Literal["clarification"] = "clarification"
    question: str
    clarifying_question: str
    options: tuple[str, ...] = ()
    reason: Literal["incomplete", "ambiguous_term", "logical_warning"]
    sql: str | None = None
    trace_id: str


class Refusal(Frozen):
    """The database doesn't hold the answer. `reason` says what is missing."""

    kind: Literal["refusal"] = "refusal"
    question: str
    reason: str
    trace_id: str


class WriteProposal(Frozen):
    """A change that is waiting for approval. Nothing has been written."""

    kind: Literal["write_proposal"] = "write_proposal"
    write_request_id: str
    sql: str
    sql_hash: str
    explanation: str
    affected_rows: int
    sample_rows: tuple[dict[str, Any], ...] = Field(repr=False)
    cascades: tuple[str, ...] = ()
    triggers: tuple[str, ...] = ()
    expires_at: datetime
    trace_id: str
