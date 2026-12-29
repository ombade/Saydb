"""A model that answers from a file, for local runs and end-to-end tests without model calls.

The file is JSON: a list of entries, each with `question` and either `sql` (answered with that
SQL) or `clarify` (`{"question": ..., "options": [...]}`, answered with a clarification). The
pipeline's three kinds of call are answered like this:

- rewrite (`Rewritten`): the entry's question, unchanged;
- completeness (`Verdict`): complete, or the entry's clarification;
- about the database itself (`StructureReply`): the entry's `structure`, or "about the data";
- generation (with tools): a `submit_sql` call with the entry's SQL;
- a dashboard: the entry's `dashboard_form` (questions), `dashboard` (the plan) or
  `dashboard_edit`, written as the model would reply;
- anything else, such as table descriptions: `LLMUnavailable`.

The entry is the one whose question appears last in the messages, so a follow-up in a
conversation finds its own entry, not the earlier one. A question no entry matches is refused
(`cannot_answer`). The API turns this on only outside production (`DBSAY_API_LLM_REPLAY_FILE`).
"""

import json
from pathlib import Path
from typing import Any

from dbsay.dashboards.planner import EditsReply, PlanReply, QuestionsReply
from dbsay.errors import ConfigError, LLMUnavailable
from dbsay.llm.base import LLMResponse, Message, ToolCall, ToolSpec
from dbsay.llm.budget import QuestionBudget
from dbsay.pipeline.structure import StructureReply
from dbsay.pipeline.understand import Rewritten, Verdict
from pydantic import BaseModel, ConfigDict, Field, ValidationError

REPLAY_MODEL = "replay"


class Clarify(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str
    options: list[str] = Field(default_factory=list)


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1)
    sql: str | None = None
    clarify: Clarify | None = None
    structure: dict[str, Any] | None = None
    dashboard_form: list[dict[str, Any]] | None = None
    dashboard: dict[str, Any] | None = None
    dashboard_edit: dict[str, Any] | None = None


class ReplayLLMClient:
    """Answers the pipeline from a fixed list of questions. Counts calls like a real model."""

    def __init__(self, entries: list[Entry]) -> None:
        self._entries = entries

    @classmethod
    def from_file(cls, path: str) -> "ReplayLLMClient":
        """Raises ConfigError for a file that is missing or doesn't hold a list of entries."""
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
            return cls([Entry.model_validate(item) for item in raw])
        except (OSError, json.JSONDecodeError, ValidationError, TypeError) as error:
            raise ConfigError(
                f"the replay file can't be used: {type(error).__name__}",
                hint="Give a JSON list of {question, sql} or {question, clarify}.",
            ) from error

    @property
    def identity(self) -> dict[str, Any]:
        return {"model": REPLAY_MODEL}

    def complete(
        self,
        messages: list[Message],
        *,
        budget: QuestionBudget,
        tools: list[ToolSpec] | None = None,
        response_schema: type[BaseModel] | None = None,
        model: str | None = None,
    ) -> LLMResponse:
        budget.charge_llm_call()
        entry = self._find(messages)
        if response_schema is Rewritten:
            question = entry.question if entry else _last_user_text(messages)
            return self._parsed(Rewritten(standalone_question=question, changed=False))
        if response_schema is Verdict:
            return self._parsed(_verdict(entry))
        if response_schema is StructureReply:
            about = entry.structure if entry else None
            reply = {"about_structure": True, **about} if about else {"about_structure": False}
            return self._parsed(StructureReply.model_validate(reply))
        if response_schema is QuestionsReply:
            asked = entry.dashboard_form if entry else None
            return self._parsed(QuestionsReply.model_validate({"questions": asked or []}))
        if response_schema is PlanReply and entry is not None and entry.dashboard is not None:
            return self._parsed(PlanReply.model_validate(entry.dashboard))
        if response_schema is EditsReply and entry is not None and entry.dashboard_edit is not None:
            return self._parsed(EditsReply.model_validate(entry.dashboard_edit))
        if response_schema is not None:
            # Table descriptions and anything else that isn't a question. Ingestion stops asking
            # after this and keeps the tables without descriptions.
            raise LLMUnavailable("the replay model answers only the questions in its file")
        if entry is None or entry.sql is None:
            reason = json.dumps({"reason": "the replay file has no SQL for this question"})
            return _call("cannot_answer", reason)
        arguments = {"sql": entry.sql, "explanation": f"Replayed for: {entry.question}"}
        return _call("submit_sql", json.dumps(arguments))

    def _find(self, messages: list[Message]) -> Entry | None:
        text = "\n".join(message.content for message in messages).casefold()
        found = [(text.rfind(entry.question.casefold()), entry) for entry in self._entries]
        best = max(found, key=lambda pair: pair[0], default=(-1, None))
        return best[1] if best[0] >= 0 else None

    def _parsed(self, value: BaseModel) -> LLMResponse:
        return LLMResponse(text=value.model_dump_json(), parsed=value, model=REPLAY_MODEL)


def _verdict(entry: Entry | None) -> Verdict:
    if entry is not None and entry.clarify is not None:
        return Verdict(
            status="needs_clarification",
            clarifying_question=entry.clarify.question,
            options=entry.clarify.options,
        )
    return Verdict(status="complete")


def _call(name: str, arguments: str) -> LLMResponse:
    call = ToolCall(id=f"replay-{name}", name=name, arguments=arguments)
    return LLMResponse(tool_calls=(call,), model=REPLAY_MODEL)


def _last_user_text(messages: list[Message]) -> str:
    users = [message.content for message in messages if message.role == "user"]
    return users[-1] if users else ""
