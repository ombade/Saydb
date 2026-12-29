"""What the planner returns: a form with questions, or a plan with charts (LLD 15.3)."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

MAX_QUESTIONS = 5
MAX_OPTIONS = 6
MAX_PLANNED = 8

ChartKind = Literal["number", "line", "area", "bar", "pie", "donut", "heatmap", "scatter", "table"]
Format = Literal["number", "money", "percent"]
Period = Literal[
    "all", "last_7_days", "last_30_days", "last_90_days", "last_12_months", "this_month",
    "this_year", "last_year",
]  # fmt: skip
ColumnName = Annotated[str, StringConstraints(max_length=200)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class FormQuestion(Strict):
    """`suggested` is one of `options`. `term` is the business word an answer would define."""

    question: str = Field(min_length=1, max_length=300)
    options: tuple[str, ...] = Field(min_length=2, max_length=MAX_OPTIONS)
    suggested: str
    term: str | None = Field(default=None, max_length=100)


class Form(Strict):
    questions: tuple[FormQuestion, ...] = Field(min_length=1, max_length=MAX_QUESTIONS)
    trace_id: str = ""


class FormAnswer(Strict):
    question: str = Field(min_length=1, max_length=300)
    answer: str = Field(min_length=1, max_length=500)


class Chart(Strict):
    """One chart. `x`, `y` and `series` name columns of the query's result.

    `date_column` is the base column the dashboard's date range applies to, written
    `schema.table.column`. None means the range doesn't narrow this chart.
    """

    title: Title
    kind: ChartKind
    sql: str = Field(min_length=1, max_length=8_000)
    x: str | None = Field(default=None, max_length=200)
    y: tuple[ColumnName, ...] = Field(default=(), max_length=6)
    series: str | None = Field(default=None, max_length=200)
    date_column: str | None = Field(default=None, max_length=300)
    format: Format = "number"


class LeftOut(Strict):
    title: str
    reason: str


class DashboardPlan(Strict):
    title: Title
    charts: tuple[Chart, ...]
    left_out: tuple[LeftOut, ...] = ()
    assumptions: tuple[str, ...] = ()
    period: Period = "all"
    trace_id: str = ""


class Edit(Strict):
    """One change to a dashboard. `target` is the id of the chart to replace or remove."""

    action: Literal["add", "replace", "remove"]
    target: str | None = None
    chart: Chart | None = None


class DashboardEdit(Strict):
    """`note` says in a sentence what changes, or why nothing can."""

    edits: tuple[Edit, ...]
    note: str = ""
    left_out: tuple[LeftOut, ...] = ()
    trace_id: str = ""
