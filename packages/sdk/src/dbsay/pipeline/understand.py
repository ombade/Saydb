"""Make a question stand on its own, and decide whether it can be answered (LLD 9.2, 9.5)."""

from collections.abc import Sequence
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from dbsay.llm import LLMClient, QuestionBudget
from dbsay.models import Dialect, Frozen, GlossaryTerm, TableRecord, Turn
from dbsay.prompts import load_prompt
from dbsay.security.untrusted import one_line, wrap_untrusted
from dbsay.tools.glossary_lookup import describe_term

REWRITE_VERSION = 1
COMPLETENESS_VERSION = 1
HISTORY_TURNS = 6
NO_SQL = "(none: this was a question about the tables themselves)"
MAX_COLUMNS = 40
MAX_DESCRIPTION = 200


class Calendar(Frozen):
    """`as_of` is the date that counts as today."""

    as_of: date
    timezone: str = "UTC"
    week_starts: str = "monday"


class Rewritten(BaseModel):
    standalone_question: str = Field(min_length=1)
    changed: bool


class Verdict(BaseModel):
    status: Literal["complete", "needs_clarification"]
    clarifying_question: str = ""
    options: list[str] = Field(default_factory=list)
    reason: Literal["incomplete", "ambiguous_term"] = "incomplete"
    assumptions: list[str] = Field(default_factory=list)

    @property
    def asks(self) -> bool:
        """Whether to ask. Wanting to ask without saying what is no use to the user."""
        return self.status == "needs_clarification" and bool(self.clarifying_question.strip())


def rewrite(
    client: LLMClient,
    question: str,
    history: Sequence[Turn],
    budget: QuestionBudget,
    model: str | None = None,
) -> str:
    """Return the question with what it takes from earlier ones. No history means no model call."""
    if not history:
        return question
    turns = [
        turn if turn.sql else turn.model_copy(update={"sql": NO_SQL})
        for turn in history[-HISTORY_TURNS:]
    ]
    message = load_prompt("rewrite", REWRITE_VERSION).message(
        "user", history=turns, question=question
    )
    reply = client.complete([message], budget=budget, response_schema=Rewritten, model=model)
    assert isinstance(reply.parsed, Rewritten)  # noqa: S101 - the client checked it
    return reply.parsed.standalone_question if reply.parsed.changed else question


def check_completeness(
    client: LLMClient,
    question: str,
    tables: Sequence[TableRecord],
    glossary: Sequence[GlossaryTerm],
    calendar: Calendar,
    budget: QuestionBudget,
    model: str | None = None,
    dialect: Dialect = "postgres",
) -> Verdict:
    """Ask a model whether the question is clear. `tables` are those search found for it."""
    terms = "\n".join(describe_term(term, dialect) for term in glossary)
    message = load_prompt("completeness", COMPLETENESS_VERSION).message(
        "user",
        question=question,
        as_of=calendar.as_of.isoformat(),
        timezone=calendar.timezone,
        week_starts=calendar.week_starts.capitalize(),
        tables=wrap_untrusted("\n".join(map(_describe, tables))) if tables else "(none found)",
        glossary=wrap_untrusted(terms) if terms else "",
    )
    reply = client.complete([message], budget=budget, response_schema=Verdict, model=model)
    assert isinstance(reply.parsed, Verdict)  # noqa: S101 - the client checked it
    return reply.parsed


def _describe(table: TableRecord) -> str:
    names = ", ".join(column.name for column in table.columns[:MAX_COLUMNS])
    about = table.description or table.comment
    text = f"{table.ref} ({names})"
    return f"{text}: {one_line(about, MAX_DESCRIPTION)}" if about else text
