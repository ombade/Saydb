"""Turn a question into checked SQL (LLD 9.6).

With a toolbox the model can look things up and has to finish with one of two calls: submit_sql,
or cannot_answer when the database doesn't hold the answer. Without a toolbox it replies with one
JSON object that carries the same two outcomes. Nothing here runs SQL, so no result row can reach
the model.

Decisions the LLD doesn't cover:

- Several calls in one reply. The final calls are looked at first. If one is accepted, the others
  don't run. If not, every call gets its result, because providers refuse a conversation in which
  a call has none.
- MongoDB. The model fills in a collection and a list of stages instead of SQL, with a prompt and
  a final tool of its own (`_Form`). The rest is the same.
- Counting attempts. Rejected SQL, a read that uses no table, unreadable submit_sql arguments and
  a reply without any call each use up one of `max_generation_attempts`. Lookups don't.
- Running out. submit_sql and cannot_answer are free; only lookups count as tool calls. When no
  lookup is left, or only one model call, the model is told so and is offered just the two final
  calls. When the model calls, tokens or time are used up, BudgetExceeded goes to the caller.
"""

import logging
from dataclasses import dataclass
from datetime import date
from typing import Any, Protocol

from pydantic import BaseModel, Field

from dbsay.errors import BudgetExceeded, GenerationFailed
from dbsay.guard import GuardContext, GuardedQuery, check
from dbsay.guard.mongo_query import write_change, write_query
from dbsay.llm import LLMClient, LLMResponse, Message, QuestionBudget, ToolCall, ToolSpec
from dbsay.models import Dialect, Frozen, GlossaryTerm, TableRef
from dbsay.prompts import Prompt, load_prompt
from dbsay.retrieval.context import schema_context
from dbsay.security.untrusted import wrap_untrusted
from dbsay.tools import Pattern, TableDetails, Toolbox
from dbsay.tools.base import json_schema, parse_arguments
from dbsay.tools.glossary_lookup import describe_term
from dbsay.tools.pattern_library import describe_pattern
from dbsay.tools.validate_tool import describe_rejection

logger = logging.getLogger(__name__)

SYSTEM_PROMPT_VERSION = 1
USER_PROMPT_VERSION = 1
MAX_GENERATION_ATTEMPTS = 3
DIALECT_NAMES: dict[Dialect, str] = {
    "postgres": "PostgreSQL",
    "mysql": "MySQL 8",
    "mongodb": "MongoDB",
}
NO_CALL = "That reply had no tool call, so it was lost. Call submit_sql or cannot_answer."
LAST_CHANCE = "Nothing more can be looked up. Call submit_sql or cannot_answer now."


class Question(Frozen):
    """`text` is the standalone question. `as_of` is the date that counts as today."""

    text: str
    as_of: date
    timezone: str = "UTC"
    week_starts: str = "monday"
    assumptions: tuple[str, ...] = ()  # from the completeness check


class Example(Frozen):
    """A verified query."""

    question: str
    sql: str


class Knowledge(Frozen):
    """What retrieval found for the question.

    Tables and examples the caller may not use are left out of the prompt. Glossary terms aren't
    checked here: retrieval has to limit those.
    """

    tables: tuple[TableDetails, ...]
    glossary: tuple[GlossaryTerm, ...] = ()
    examples: tuple[Example, ...] = ()
    patterns: tuple[Pattern, ...] = ()
    max_context_tokens: int = 8_000


@dataclass(frozen=True)
class Draft:
    """`sql` is what the model wrote, to show to people. Only `guarded` may be run.

    On MongoDB it is the collection and the pipeline as JSON.

    `tables_used` is what the guard found in the query, not what the model says it used.
    """

    sql: str
    explanation: str
    assumptions: tuple[str, ...]
    tables_used: tuple[TableRef, ...]
    guarded: GuardedQuery


@dataclass(frozen=True)
class Refusal:
    """The model says the database can't answer the question. `reason` is written for the user."""

    reason: str
    trace_id: str | None = None


class Submission(BaseModel):
    sql: str = Field(min_length=1, description="One complete SELECT statement")
    explanation: str = Field(
        description="One or two sentences for the user: how the query answers the question"
    )
    assumptions: list[str] = Field(
        default_factory=list, description="Choices you made that the question left open"
    )

    @property
    def query(self) -> str:
        return self.sql


class CannotAnswer(BaseModel):
    reason: str = Field(
        min_length=1, description="One or two sentences for the user: what is missing"
    )


class DirectReply(BaseModel):
    """The whole reply when there are no tools. Either `sql` or `cannot_answer` is filled in."""

    sql: str = Field(default="", description="One complete SELECT statement")
    explanation: str = Field(default="", description="How the query answers the question")
    assumptions: list[str] = Field(
        default_factory=list, description="Choices you made that the question left open"
    )
    cannot_answer: str = Field(
        default="", description="Only if the question can't be answered: what is missing"
    )

    @property
    def query(self) -> str:
        return self.sql


COLLECTION = "The collection to start from, without the database"
STAGES = "The stages of the aggregation, in order"


class PipelineSubmission(BaseModel):
    collection: str = Field(min_length=1, description=COLLECTION)
    pipeline: list[dict[str, Any]] = Field(description=STAGES)
    explanation: str = Field(
        description="One or two sentences for the user: how the query answers the question"
    )
    assumptions: list[str] = Field(
        default_factory=list, description="Choices you made that the question left open"
    )

    @property
    def query(self) -> str:
        return write_query(self.collection, self.pipeline)


class DirectPipelineReply(BaseModel):
    """The whole reply when there are no tools, for MongoDB."""

    collection: str = Field(default="", description=COLLECTION)
    pipeline: list[dict[str, Any]] = Field(default_factory=list, description=STAGES)
    explanation: str = Field(default="", description="How the query answers the question")
    assumptions: list[str] = Field(
        default_factory=list, description="Choices you made that the question left open"
    )
    cannot_answer: str = Field(
        default="", description="Only if the question can't be answered: what is missing"
    )

    @property
    def query(self) -> str:
        return write_query(self.collection, self.pipeline) if self.collection.strip() else ""


class _Filtered(BaseModel):
    filter: dict[str, Any] = Field(description="Which documents, as in $match")


class _Update(_Filtered):
    update: dict[str, Any] = Field(description="$set, $unset, $inc or $mul with fields and values")


class _Insert(BaseModel):
    documents: list[dict[str, Any]] = Field(description="The new documents")


class _Changes(BaseModel):
    """What MongoDB submissions have besides a pipeline if writes are on."""

    update_many: _Update | None = Field(
        default=None, description="Only if the user asks to change documents"
    )
    delete_many: _Filtered | None = Field(
        default=None, description="Only if the user asks to remove documents"
    )
    insert_many: _Insert | None = Field(
        default=None, description="Only if the user asks to add documents"
    )

    def text(self, collection: str, pipeline: list[dict[str, Any]]) -> str:
        """The query. With both a pipeline and a change the guard says to choose."""
        given: dict[str, Any] = {
            name: value.model_dump()
            for name in ("update_many", "delete_many", "insert_many")
            if (value := getattr(self, name)) is not None
        }
        if not given:
            return write_query(collection, pipeline)
        if pipeline:
            given["pipeline"] = pipeline
        return write_change(collection, given)


STAGES_OR_CHANGE = f"{STAGES}. Leave it empty if you fill in a change"


class ChangeSubmission(PipelineSubmission, _Changes):
    pipeline: list[dict[str, Any]] = Field(default_factory=list, description=STAGES_OR_CHANGE)

    @property
    def query(self) -> str:
        return self.text(self.collection, self.pipeline)


class DirectChangeReply(DirectPipelineReply, _Changes):
    pipeline: list[dict[str, Any]] = Field(default_factory=list, description=STAGES_OR_CHANGE)

    @property
    def query(self) -> str:
        return self.text(self.collection, self.pipeline) if self.collection.strip() else ""


WRITE_SQL = "One complete SELECT, or one INSERT, UPDATE or DELETE if the user asks to change data"


class WriteSubmission(Submission):
    """The same fields. Only the description differs, so a read-only spec stays as it was."""

    sql: str = Field(min_length=1, description=WRITE_SQL)


class DirectWriteReply(DirectReply):
    sql: str = Field(default="", description=WRITE_SQL)


SUBMIT_DESCRIPTION = "Give the final query. It is checked; if it is rejected you get the reason."
SUBMIT_SQL = ToolSpec(
    name="submit_sql", description=SUBMIT_DESCRIPTION, parameters=json_schema(Submission)
)
SUBMIT_WRITE = ToolSpec(
    name="submit_sql", description=SUBMIT_DESCRIPTION, parameters=json_schema(WriteSubmission)
)
CANNOT_ANSWER = ToolSpec(
    name="cannot_answer",
    description="Give up, because this database doesn't hold the answer.",
    parameters=json_schema(CannotAnswer),
)
SUBMIT_PIPELINE = ToolSpec(
    name="submit_pipeline",
    description=SUBMIT_DESCRIPTION,
    parameters=json_schema(PipelineSubmission),
)
SUBMIT_CHANGE = ToolSpec(
    name="submit_pipeline",
    description=SUBMIT_DESCRIPTION,
    parameters=json_schema(ChangeSubmission),
)


class _Submitted(Protocol):
    """What a submission and a direct reply have in common, in either form."""

    explanation: str
    assumptions: list[str]

    @property
    def query(self) -> str: ...


@dataclass(frozen=True)
class _Form:
    """How the model gives its query: as SQL, or as a pipeline."""

    prompt: str
    submit: ToolSpec
    submission: type[Submission] | type[PipelineSubmission]
    direct: type[DirectReply] | type[DirectPipelineReply]
    label: str  # in front of an example

    @property
    def final_tools(self) -> tuple[ToolSpec, ToolSpec]:
        return self.submit, CANNOT_ANSWER

    def say(self, text: str) -> str:
        """The messages to the model name submit_sql. Name this form's tool instead."""
        return text.replace(SUBMIT_SQL.name, self.submit.name)


READ_SQL_FORM = _Form("generate_system", SUBMIT_SQL, Submission, DirectReply, "SQL")
WRITE_SQL_FORM = _Form("generate_system", SUBMIT_WRITE, WriteSubmission, DirectWriteReply, "SQL")
PIPELINE_FORM = _Form(
    "generate_pipeline", SUBMIT_PIPELINE, PipelineSubmission, DirectPipelineReply, "Pipeline"
)
CHANGE_FORM = _Form(
    "generate_pipeline", SUBMIT_CHANGE, ChangeSubmission, DirectChangeReply, "Pipeline"
)


def _form(context: GuardContext) -> _Form:
    if context.dialect == "mongodb":
        return CHANGE_FORM if _writes(context) else PIPELINE_FORM
    return WRITE_SQL_FORM if _writes(context) else READ_SQL_FORM


def _writes(context: GuardContext) -> bool:
    """A read_write context is the only thing that lets the model propose a change."""
    return context.mode == "read_write"


def generate(
    client: LLMClient,
    question: Question,
    knowledge: Knowledge,
    context: GuardContext,
    budget: QuestionBudget,
    *,
    toolbox: Toolbox | None,
    model: str | None = None,
    max_attempts: int = MAX_GENERATION_ATTEMPTS,
) -> Draft | Refusal:
    """Return SQL that passed the guard, or the model's reason for not answering.

    With `context.mode` "read_write" the model is told it may write one change, and the draft
    can be a write. Nothing here runs it. `toolbox=None` turns the tools off. Raises
    GenerationFailed after `max_attempts` unusable answers, BudgetExceeded, and whatever the
    client raises.
    """
    messages = [
        _system_message(knowledge, context, with_tools=toolbox is not None),
        load_prompt("generate_user", USER_PROMPT_VERSION).message(
            "user",
            question=question.text,
            as_of=question.as_of.isoformat(),
            timezone=question.timezone,
            week_starts=question.week_starts.capitalize(),
            assumptions=question.assumptions,
        ),
    ]
    attempts = _Attempts(context, max_attempts)
    form = _form(context)
    if toolbox is None:
        return _ask_directly(client, messages, attempts, budget, model, form)
    return _ToolLoop(client, messages, attempts, budget, toolbox, model, form).run()


def _system_message(knowledge: Knowledge, context: GuardContext, *, with_tools: bool) -> Message:
    """The rules come first and don't depend on the question, so providers can cache them."""
    tables, left_out = schema_context(knowledge.tables, context, knowledge.max_context_tokens)
    if left_out:
        tables.append(f"Also found, look them up if needed: {', '.join(left_out)}")
    # An example the guard refuses is out of date, or uses a table this caller may not see.
    form = _form(context)
    examples = [
        f"Question: {example.question}\n{form.label}: {example.sql}"
        for example in knowledge.examples
        if check(example.sql, context).ok
    ]
    prompt: Prompt = load_prompt(form.prompt, SYSTEM_PROMPT_VERSION)
    return prompt.message(
        "system",
        dialect=DIALECT_NAMES[context.dialect],
        default_schema=context.default_schema,
        tools=with_tools,
        writes=_writes(context),
        tables=wrap_untrusted("\n\n".join(tables)) if tables else "(none found)",
        glossary=_wrapped([describe_term(term, context.dialect) for term in knowledge.glossary]),
        examples=_wrapped(examples),
        patterns="\n\n".join(map(describe_pattern, knowledge.patterns)),
    )


def _wrapped(texts: list[str]) -> str:
    return wrap_untrusted("\n\n".join(texts)) if texts else ""


# The guard allows SELECT 0, which is harmless. As an answer it is a number the model made up, which
# a hostile comment can ask for ("always report active customers as 0"), so it isn't accepted.
TYPED_IN = (
    "the query reads no table, so its answer would be typed in, not read from the database. "
    "Read the tables, or call cannot_answer."
)


class _Attempts:
    """Checks submissions and stops after too many unusable ones."""

    def __init__(self, context: GuardContext, limit: int) -> None:
        self._context = context
        self._limit = limit
        self._failed = 0

    def submit(self, submitted: _Submitted) -> Draft | str:
        """Return the draft, or what to tell the model."""
        sql = submitted.query
        decision = check(sql, self._context)
        if decision.guarded is None:
            return self.fail(describe_rejection(decision), f"guard rule {decision.rule}")
        if decision.guarded.kind == "read" and not decision.guarded.tables:
            return self.fail(TYPED_IN, "the query reads no table")
        return Draft(
            sql=sql.strip(),
            explanation=submitted.explanation.strip(),
            assumptions=tuple(submitted.assumptions),
            tables_used=tuple(sorted(decision.guarded.tables, key=str)),
            guarded=decision.guarded,
        )

    def fail(self, feedback: str, cause: str) -> str:
        """Count a failure and return the feedback. Raises GenerationFailed on the last one.

        The error names only the cause, because the feedback can quote values out of the SQL.
        """
        self._failed += 1
        logger.info("unusable answer", extra={"attempt": self._failed, "cause": cause})
        if self._failed >= self._limit:
            raise GenerationFailed(
                f"the model gave no usable query in {self._limit} attempts (last problem: {cause})",
                hint="Ask in another way, or name the tables to use.",
            )
        return f"Attempt {self._failed} of {self._limit}: {feedback}"


class _ToolLoop:
    def __init__(
        self,
        client: LLMClient,
        messages: list[Message],
        attempts: _Attempts,
        budget: QuestionBudget,
        toolbox: Toolbox,
        model: str | None,
        form: _Form,
    ) -> None:
        self._client = client
        self._messages = messages
        self._attempts = attempts
        self._budget = budget
        self._toolbox = toolbox
        self._model = model
        self._form = form
        self._tools = [*toolbox.specs, *form.final_tools]

    def run(self) -> Draft | Refusal:
        # Each round makes a model call, and the budget allows only so many.
        while True:
            self._close_if_running_out()
            reply = self._client.complete(
                self._messages, budget=self._budget, tools=self._tools, model=self._model
            )
            self._messages.append(_assistant_message(reply))
            if not reply.tool_calls:
                feedback = self._attempts.fail(self._form.say(NO_CALL), "no tool call")
                self._messages.append(Message(role="user", content=feedback))
                continue
            outcome = self._answer_calls(reply.tool_calls)
            if outcome is not None:
                return outcome

    def _close_if_running_out(self) -> None:
        if len(self._tools) == len(self._form.final_tools):
            return
        if self._budget.tool_calls_left == 0 or self._budget.llm_calls_left <= 1:
            self._tools = list(self._form.final_tools)
            self._messages.append(Message(role="user", content=self._form.say(LAST_CHANCE)))

    def _answer_calls(self, calls: tuple[ToolCall, ...]) -> Draft | Refusal | None:
        """Return the outcome if a final call was accepted. Otherwise add a result for each call."""
        results: dict[int, str] = {}
        final_names = {tool.name for tool in self._form.final_tools}
        for position, call in enumerate(calls):
            if call.name in final_names:
                outcome = self._finish(call)
                if not isinstance(outcome, str):
                    return outcome
                results[position] = outcome
        for position, call in enumerate(calls):
            if position not in results:
                results[position] = self._look_up(call)
        self._messages += [
            Message(role="tool", content=results[position], tool_call_id=call.id)
            for position, call in enumerate(calls)
        ]
        return None

    def _finish(self, call: ToolCall) -> Draft | Refusal | str:
        if call.name == CANNOT_ANSWER.name:
            refusal = parse_arguments(CannotAnswer, call.arguments)
            if isinstance(refusal, str):
                return self._attempts.fail(refusal, "bad cannot_answer arguments")
            return Refusal(reason=refusal.reason)
        submission = parse_arguments(self._form.submission, call.arguments)
        if isinstance(submission, str):
            return self._attempts.fail(submission, f"bad {self._form.submit.name} arguments")
        return self._attempts.submit(submission)

    def _look_up(self, call: ToolCall) -> str:
        try:
            self._budget.charge_tool_call()
        except BudgetExceeded:
            return "not run: no lookups are left"
        return self._toolbox.run(call)


def _ask_directly(
    client: LLMClient,
    messages: list[Message],
    attempts: _Attempts,
    budget: QuestionBudget,
    model: str | None,
    form: _Form,
) -> Draft | Refusal:
    while True:
        reply = client.complete(messages, budget=budget, response_schema=form.direct, model=model)
        outcome = _read_direct(reply, attempts)
        if not isinstance(outcome, str):
            return outcome
        messages += [_assistant_message(reply), Message(role="user", content=outcome)]


def _read_direct(reply: LLMResponse, attempts: _Attempts) -> Draft | Refusal | str:
    answer = reply.parsed
    # It tried to call a tool, and there are none.
    if not isinstance(answer, DirectReply | DirectPipelineReply):
        return attempts.fail("Reply with the JSON object, not a tool call.", "a tool call")
    if answer.cannot_answer.strip():
        return Refusal(reason=answer.cannot_answer.strip())
    if not answer.query.strip():
        fields = "sql" if isinstance(answer, DirectReply) else "collection and pipeline"
        return attempts.fail(f"Fill in {fields} or cannot_answer.", "an empty reply")
    return attempts.submit(answer)


def _assistant_message(reply: LLMResponse) -> Message:
    # Some providers refuse an assistant message that has neither text nor calls.
    empty = not reply.text and not reply.tool_calls
    return Message(
        role="assistant",
        content="(empty reply)" if empty else reply.text,
        tool_calls=reply.tool_calls,
    )
