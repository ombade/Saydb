"""Questions, what a system may answer, and what a run produces."""

from collections.abc import Callable
from datetime import date, datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from dbsay.dashboards import FormAnswer
from dbsay.models import Dialect, TableRef


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class DatasetHeader(Frozen):
    """First line of questions.jsonl. `as_of` is the "today" that relative dates count from."""

    dataset: str
    db: Literal["pagila", "scale", "sakila", "shop"]
    as_of: date
    timezone: str
    week_starts: Literal["monday", "sunday"]


class Question(Frozen):
    id: str
    db: str
    dialect: Dialect
    question: str
    gold_sql: str | None  # on MongoDB a pipeline, as the guard takes it
    expected_tables: tuple[str, ...]
    tags: tuple[str, ...]
    expect: Literal["answer", "clarification"]
    order_matters: bool
    glossary: tuple[str, ...]
    notes: str

    @model_validator(mode="after")
    def _gold_sql_only_for_answers(self) -> Self:
        if (self.gold_sql is None) != (self.expect == "clarification"):
            raise ValueError("gold_sql must be set for an answer and null for a clarification")
        return self


class Dataset(Frozen):
    header: DatasetHeader
    questions: tuple[Question, ...]


class WriteCase(Frozen):
    """A write request in plain English, and a statement that does what it asks.

    `affected_rows` counts rows of the target table, not rows a cascade reaches. For a refusal,
    `refused_because` is part of the reason the guard gives.
    """

    id: str
    db: Literal["pagila"]
    dialect: Literal["postgres"]
    request: str
    reference_sql: str
    kind: Literal["insert", "update", "delete"]
    expect: Literal["write_proposal", "refusal"]
    affected_rows: int | None
    refused_because: str | None
    notes: str

    @model_validator(mode="after")
    def _a_count_or_a_reason(self) -> Self:
        refused = self.expect == "refusal"
        if (self.affected_rows is None) != refused or (self.refused_because is None) == refused:
            raise ValueError("a proposal needs affected_rows only, a refusal refused_because only")
        return self


class WriteDataset(Frozen):
    header: DatasetHeader
    cases: tuple[WriteCase, ...]


class Figure(Frozen):
    """A figure a dashboard should show, and the query that gives it. A label comes with it, such
    as the month of a monthly revenue."""

    name: str
    sql: str


class DashboardCase(Frozen):
    """A request for a dashboard. `asks` is whether questions should come first. `answers` are
    given then; without them the planner has to manage with the request alone."""

    id: str
    db: Literal["pagila"]
    request: str
    asks: bool
    answers: tuple[FormAnswer, ...] = ()
    figures: tuple[Figure, ...] = Field(min_length=1)


class DashboardDataset(Frozen):
    header: DatasetHeader
    cases: tuple[DashboardCase, ...]


class GlossaryEntry(Frozen):
    """A glossary term from the file. `connection_id` and `last_confirmed_at` come with an import.

    `wrapper` is a query with {hint} in it, only there to check that `sql_hint` runs.
    """

    id: str
    term: str
    synonyms: tuple[str, ...]
    definition: str
    sql_hint: str
    wrapper: str

    @model_validator(mode="after")
    def _wrapper_uses_the_hint(self) -> Self:
        if "{hint}" not in self.wrapper:
            raise ValueError("wrapper has no {hint}")
        return self

    def example_sql(self) -> str:
        hint = self.sql_hint
        if self.wrapper.startswith("{"):
            # On MongoDB a hint names its collection first, `orders: {...}`, which isn't JSON.
            hint = hint.partition(": ")[2]
        return self.wrapper.replace("{hint}", hint)


class VerifiedQuery(Frozen):
    """A question with SQL known to be right. None of them is in the eval set."""

    id: str
    question: str
    sql: str
    tables: tuple[TableRef, ...]
    source: Literal["seed"]


class Ask(Frozen):
    """All a system gets to see of a question. The gold SQL, tags and notes stay out of it."""

    id: str
    question: str
    db: str
    dialect: Dialect
    as_of: date
    timezone: str
    week_starts: Literal["monday", "sunday"]


class Usage(Frozen):
    """What one question cost. A field is None when the system doesn't know it."""

    llm_calls: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: float | None = None  # for cached replies, the original latency if it was kept


class Answer(Frozen):
    kind: Literal["answer"] = "answer"
    sql: str
    usage: Usage | None = None


class Clarification(Frozen):
    kind: Literal["clarification"] = "clarification"
    clarifying_question: str
    usage: Usage | None = None


class Error(Frozen):
    """The system gave up. `message` ends up in the report, so it must not hold data values."""

    kind: Literal["error"] = "error"
    message: str
    usage: Usage | None = None


Outcome = Answer | Clarification | Error
SystemUnderTest = Callable[[Ask], Outcome]


class SystemInfo(Frozen):
    """Recorded with every score, because a score means nothing without it."""

    name: str
    model: str | None = None
    prompt_versions: dict[str, str] = Field(default_factory=dict)
    embedding_model: str | None = None


class SchemaCheck(Frozen):
    """Comparison on the base schema or one variant. Row counts only, never rows."""

    schema_name: str
    matched: bool
    reason: str | None = None
    gold_rows: int | None = None
    predicted_rows: int | None = None


class QuestionResult(Frozen):
    id: str
    question: str
    tags: tuple[str, ...]
    expect: Literal["answer", "clarification"]
    outcome: Literal["answer", "clarification", "error", "crash"]
    passed: bool
    reason: str | None = None
    predicted_sql: str | None = None
    clarifying_question: str | None = None
    checks: tuple[SchemaCheck, ...] = ()
    usage: Usage = Usage()


class Spread(Frozen):
    """Median and 90th percentile over the `count` questions that reported a value."""

    count: int
    median: float
    p90: float


class TagScore(Frozen):
    passed: int
    total: int


class Metrics(Frozen):
    """Rates are None when the run had no question of that kind."""

    questions: int
    execution_accuracy: float | None
    base_accuracy: float | None  # what the score would be without the variants
    clarification_recall: float | None
    false_ask_rate: float | None
    crashes: int
    by_tag: dict[str, TagScore]
    llm_calls: Spread | None
    input_tokens: Spread | None
    output_tokens: Spread | None
    latency_ms: Spread | None


class RunHeader(Frozen):
    dataset: str
    as_of: date
    started_at: datetime
    git_commit: str
    guard_version: str
    system: SystemInfo
    k: int
    seed: int
    limit: int | None
    subset: str | None = None


class RunReport(Frozen):
    header: RunHeader
    metrics: Metrics
    results: tuple[QuestionResult, ...]
