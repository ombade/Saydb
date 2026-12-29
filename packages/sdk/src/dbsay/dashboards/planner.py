"""Turn a request into a form, a plan or changes to a dashboard (LLD 15.3).

The model sees the tables, the glossary and the request, never rows. Every query it writes goes
through the guard with the caller's tables, and its columns are compared with what the chart
needs. Charts that fail go back once with the reasons; the ones that fail again are left out and
the person is told which.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel, Field, ValidationError
from sqlglot import exp

from dbsay.dashboards.models import (
    MAX_OPTIONS,
    MAX_PLANNED,
    MAX_QUESTIONS,
    Chart,
    DashboardEdit,
    DashboardPlan,
    Edit,
    Form,
    FormAnswer,
    FormQuestion,
    LeftOut,
    Period,
)
from dbsay.dashboards.narrow import DATES
from dbsay.errors import BudgetExceeded, GenerationFailed, LLMUnavailable
from dbsay.guard import GuardContext, check
from dbsay.guard.rules import parse_single_statement
from dbsay.llm import LLMClient, Message, QuestionBudget
from dbsay.models import GlossaryTerm
from dbsay.pipeline.generate import DIALECT_NAMES
from dbsay.pipeline.understand import Calendar
from dbsay.prompts import load_prompt
from dbsay.retrieval.context import schema_context
from dbsay.security.untrusted import one_line, wrap_untrusted
from dbsay.tools import TableDetails
from dbsay.tools.glossary_lookup import describe_term

FORM_VERSION = 1
PLAN_VERSION = 1
MAX_REASON = 300
MAX_EDITS = 12


@dataclass(frozen=True)
class Known:
    """What retrieval found for the request, and what the caller may use."""

    tables: tuple[TableDetails, ...]
    glossary: tuple[GlossaryTerm, ...]
    context: GuardContext
    max_context_tokens: int


@dataclass(frozen=True)
class CurrentChart:
    """A chart that is on the dashboard now, for changes in words."""

    id: str
    chart: Chart


# What the model replies. Looser than the public models: a sixth question or a long title is cut
# here instead of costing another call.


class _Question(BaseModel):
    question: str
    options: list[str]
    suggested: str = ""
    term: str | None = None


class QuestionsReply(BaseModel):
    questions: list[_Question] = Field(description=f"0 to {MAX_QUESTIONS} questions")


class _Chart(BaseModel):
    title: str
    kind: str = Field(description="number, line, area, bar, pie, donut, heatmap, scatter or table")
    sql: str
    x: str | None = None
    y: list[str] = Field(default_factory=list)
    series: str | None = None
    # Without a default the model has to decide, instead of leaving it out unnoticed.
    date_column: str | None = Field(description="schema.table.column, or null if there is none")
    format: str = "number"


class _LeftOut(BaseModel):
    title: str
    reason: str


class PlanReply(BaseModel):
    title: str
    charts: list[_Chart]
    left_out: list[_LeftOut] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    period: Period = "all"


class _Edit(BaseModel):
    action: str = Field(description="add, replace or remove")
    target: str | None = None
    chart: _Chart | None = None


class EditsReply(BaseModel):
    edits: list[_Edit]
    note: str = ""


class RepairReply(BaseModel):
    charts: list[_Chart] = Field(description="the corrected charts, in the order they were listed")


def ask_form(
    client: LLMClient,
    request: str,
    known: Known,
    calendar: Calendar,
    budget: QuestionBudget,
    model: str | None = None,
) -> Form | None:
    """The questions to ask first, or None when the request says enough."""
    message = load_prompt("dashboard_form", FORM_VERSION).message(
        "user",
        request=request,
        as_of=calendar.as_of.isoformat(),
        max_questions=MAX_QUESTIONS,
        tables=_tables(known),
        glossary=_glossary(known),
    )
    reply = client.complete([message], budget=budget, response_schema=QuestionsReply, model=model)
    assert isinstance(reply.parsed, QuestionsReply)  # noqa: S101 - the client checked it
    questions = [
        question for item in reply.parsed.questions if (question := _question(item)) is not None
    ]
    return Form(questions=tuple(questions[:MAX_QUESTIONS])) if questions else None


def plan_charts(
    client: LLMClient,
    request: str,
    answers: Sequence[FormAnswer],
    known: Known,
    calendar: Calendar,
    budget: QuestionBudget,
    model: str | None = None,
) -> DashboardPlan:
    """Raises GenerationFailed if no chart is left after the checks."""
    messages = [_system(known, calendar), Message(role="user", content=describe(request, answers))]
    reply = client.complete(messages, budget=budget, response_schema=PlanReply, model=model)
    plan = reply.parsed
    assert isinstance(plan, PlanReply)  # noqa: S101 - the client checked it
    checked = _check_all(
        client, messages, reply.text, plan.charts[:MAX_PLANNED], known, budget, model
    )
    charts = _with_dates([chart for chart in checked if isinstance(chart, Chart)], known.context)
    failed = [item for item in checked if isinstance(item, LeftOut)]
    charts = _off_views(client, messages, reply.text, charts, known, budget, model)
    if not charts:
        raise GenerationFailed(
            "no chart could be planned for this request",
            hint="Name the figures you want to see, or check on the Schema page that the"
            " database has them.",
        )
    return DashboardPlan(
        title=_cut(plan.title, 120) or "Dashboard",
        charts=tuple(charts),
        left_out=(
            *(
                LeftOut(title=_cut(item.title, 120), reason=_cut(item.reason, MAX_REASON))
                for item in plan.left_out[:MAX_PLANNED]
            ),
            *failed,
        ),
        assumptions=tuple(_cut(text, MAX_REASON) for text in plan.assumptions[:MAX_PLANNED]),
        period=plan.period,
    )


def _off_views(
    client: LLMClient,
    messages: list[Message],
    reply: str,
    charts: list[Chart],
    known: Known,
    budget: QuestionBudget,
    model: str | None,
) -> list[Chart]:
    """Ask once for a dated version of charts that read a view without a date.

    Models like a view that already has the totals, but the date range can't narrow it, so half
    a dashboard would ignore the range. A chart that doesn't come back dated stays as it was.
    """
    views = {str(item.table.ref) for item in known.tables if "view" in item.table.kind}
    undated = [
        index
        for index, chart in enumerate(charts)
        if chart.date_column is None and views & _tables_read(chart.sql, known.context)
    ]
    if not undated or not any(chart.date_column for chart in charts):
        return charts
    titles = "\n".join(
        f"{number}. {charts[index].title}" for number, index in enumerate(undated, 1)
    )
    again = _again(
        client,
        messages,
        reply,
        "These charts read a view that has no date, so the dashboard's date range can't narrow"
        f" them:\n{titles}\n\nSend only these charts again, in this order, in charts. Read the"
        " tables behind the view instead, and fill in date_column.",
        budget,
        model,
    )
    result = list(charts)
    for index, draft in zip(undated, again, strict=False):
        chart = _checked(draft, known.context)
        if isinstance(chart, Chart) and chart.date_column is not None:
            result[index] = chart
    return result


def _tables_read(sql: str, context: GuardContext) -> set[str]:
    guarded = check(sql, context).guarded
    return {str(table) for table in guarded.tables} if guarded else set()


def _again(
    client: LLMClient,
    messages: list[Message],
    reply: str,
    request: str,
    budget: QuestionBudget,
    model: str | None,
) -> list[_Chart]:
    """Send some charts back to the model. Nothing if it can't answer: what the caller has
    already is still worth showing."""
    sent = [
        *messages,
        Message(role="assistant", content=reply),
        Message(role="user", content=request),
    ]
    try:
        again = client.complete(sent, budget=budget, response_schema=RepairReply, model=model)
    except (BudgetExceeded, GenerationFailed, LLMUnavailable):
        return []
    assert isinstance(again.parsed, RepairReply)  # noqa: S101 - the client checked it
    return again.parsed.charts


def _with_dates(charts: Sequence[Chart], context: GuardContext) -> list[Chart]:
    """Give a chart without a date the one another chart of the plan uses on the same table, so
    the date range covers as many charts as it can."""
    dates = list(dict.fromkeys(chart.date_column for chart in charts if chart.date_column))
    return [
        chart
        if chart.date_column
        else chart.model_copy(
            update={
                "date_column": next(
                    (
                        date
                        for date in dates
                        if check_chart(chart.model_copy(update={"date_column": date}), context)
                        is None
                    ),
                    None,
                )
            }
        )
        for chart in charts
    ]


def edit_charts(
    client: LLMClient,
    request: str,
    current: Sequence[CurrentChart],
    known: Known,
    calendar: Calendar,
    budget: QuestionBudget,
    model: str | None = None,
) -> DashboardEdit:
    """Changes to the charts of a dashboard. Edits that name no chart of it are dropped."""
    messages = [_system(known, calendar, current), Message(role="user", content=request)]
    reply = client.complete(messages, budget=budget, response_schema=EditsReply, model=model)
    assert isinstance(reply.parsed, EditsReply)  # noqa: S101 - the client checked it
    ids = {item.id for item in current}
    wanted = [
        item
        for item in reply.parsed.edits[:MAX_EDITS]
        if (item.action == "add" and item.chart is not None)
        or (item.action == "replace" and item.chart is not None and item.target in ids)
        or (item.action == "remove" and item.target in ids)
    ]
    drafts = [item.chart for item in wanted if item.action != "remove" and item.chart is not None]
    checked = iter(_check_all(client, messages, reply.text, drafts, known, budget, model))
    edits: list[Edit] = []
    failed: list[LeftOut] = []
    for item in wanted:
        if item.action == "remove":
            edits.append(Edit(action="remove", target=item.target))
            continue
        chart = next(checked)
        if isinstance(chart, LeftOut):
            failed.append(chart)
        elif item.action == "replace":
            edits.append(Edit(action="replace", target=item.target, chart=chart))
        else:
            edits.append(Edit(action="add", chart=chart))
    return DashboardEdit(
        edits=tuple(edits), note=_cut(reply.parsed.note, MAX_REASON), left_out=tuple(failed)
    )


def describe(request: str, answers: Sequence[FormAnswer]) -> str:
    """The request with the answers of the form, as the model and retrieval read it."""
    lines = [f"Request: {request}"]
    if answers:
        lines.append("Answers to our questions:")
        lines += [f"- {one_line(item.question)} {one_line(item.answer)}" for item in answers]
    return "\n".join(lines)


def check_chart(chart: Chart, context: GuardContext) -> str | None:
    """Why the chart can't be used, in words for the model, or None if it can."""
    decision = check(chart.sql, context)
    if decision.guarded is None:
        return "; ".join(decision.reasons)
    if not decision.guarded.tables:
        return "the query reads no table"
    statement = parse_single_statement(chart.sql, context.dialect)
    names = statement.named_selects if isinstance(statement, exp.Query) else []
    used = [name for name in (chart.x, *chart.y, chart.series) if name is not None]
    missing = [name for name in used if name not in names]
    if missing:
        return (
            f"the query has no output column named {', '.join(missing)}; it has {', '.join(names)}"
        )
    if problem := _wrong_shape(chart):
        return problem
    if chart.date_column is not None:
        return _wrong_date(chart.date_column, context, {str(t) for t in decision.guarded.tables})
    return None


def _wrong_shape(chart: Chart) -> str | None:
    kind = chart.kind
    if kind == "table":
        return None
    if not chart.y:
        return f"a {kind} chart needs a figure in y"
    if kind != "number" and chart.x is None:
        return f"a {kind} chart needs x"
    if kind in ("number", "pie", "donut", "heatmap", "scatter") and len(chart.y) != 1:
        return f"a {kind} chart takes one figure in y"
    if kind == "heatmap" and chart.series is None:
        return "a heatmap needs the second category in series"
    if chart.series is not None and len(chart.y) > 1:
        return "use series or several figures in y, not both"
    return None


def _wrong_date(name: str, context: GuardContext, read: set[str]) -> str | None:
    for table, columns in context.tables.items():
        column = name.removeprefix(f"{table}.")
        if column != name and column in columns and context.permits(table):
            if str(table) not in read:
                return f"date_column is in {table}, which the query doesn't read"
            if not columns[column].lower().startswith(DATES):
                return f"{name} is not a date"
            return None
    return f"date_column {one_line(name, 100)} is unknown; write it as schema.table.column"


def _check_all(
    client: LLMClient,
    messages: list[Message],
    reply: str,
    drafts: Sequence[_Chart],
    known: Known,
    budget: QuestionBudget,
    model: str | None,
) -> list[Chart | LeftOut]:
    """Check each chart, and let the model correct the failed ones once. Keeps the order."""
    results = [_checked(draft, known.context) for draft in drafts]
    broken = [index for index, result in enumerate(results) if isinstance(result, LeftOut)]
    if not broken:
        return results
    problems = "\n".join(
        f"{number}. {result.title}: {result.reason}"
        for number, index in enumerate(broken, 1)
        if isinstance(result := results[index], LeftOut)
    )
    again = _again(
        client,
        messages,
        reply,
        f"These {len(broken)} charts were rejected:\n{problems}\n\n"
        "Send only these charts again, corrected and in this order, in charts.",
        budget,
        model,
    )
    for index, draft in zip(broken, again, strict=False):
        results[index] = _checked(draft, known.context)
    return results


def _checked(draft: _Chart, context: GuardContext) -> Chart | LeftOut:
    title = _cut(draft.title, 120) or "Untitled chart"
    try:
        chart = Chart.model_validate(
            {
                **draft.model_dump(),
                "title": title,
                "x": draft.x or None,
                "y": tuple(name for name in draft.y if name),
                "series": draft.series or None,
                "date_column": _full_name(draft.date_column, context),
                "format": draft.format if draft.format in ("money", "percent") else "number",
            }
        )
    except ValidationError as error:
        fields = ", ".join(str(item["loc"][0]) for item in error.errors(include_input=False))
        return LeftOut(title=title, reason=f"these fields are not valid: {fields}")
    reason = check_chart(chart, context)
    return chart if reason is None else LeftOut(title=title, reason=_cut(reason, MAX_REASON))


def _full_name(name: str | None, context: GuardContext) -> str | None:
    """Models often leave out the default schema."""
    if not name:
        return None
    return f"{context.default_schema}.{name}" if name.count(".") == 1 else name


def _question(item: _Question) -> FormQuestion | None:
    options = list(dict.fromkeys(_cut(option, 200) for option in item.options if option.strip()))
    text = _cut(item.question, 300)
    if not text or len(options) < 2:
        return None  # nothing to choose from
    options = options[:MAX_OPTIONS]
    suggested = _cut(item.suggested, 200)
    return FormQuestion(
        question=text,
        options=tuple(options),
        suggested=suggested if suggested in options else options[0],
        term=_cut(item.term, 100) if item.term and item.term.strip() else None,
    )


def _system(known: Known, calendar: Calendar, current: Sequence[CurrentChart] = ()) -> Message:
    context = known.context
    return load_prompt("dashboard_plan", PLAN_VERSION).message(
        "system",
        dialect=DIALECT_NAMES[context.dialect],
        default_schema=context.default_schema,
        as_of=calendar.as_of.isoformat(),
        max_charts=MAX_PLANNED,
        tables=_tables(known),
        glossary=_glossary(known),
        current=wrap_untrusted("\n\n".join(map(_describe_chart, current))) if current else "",
    )


def _describe_chart(item: CurrentChart) -> str:
    return f"id {item.id}\n{item.chart.model_dump_json(exclude_none=True)}"


def _tables(known: Known) -> str:
    described, _ = schema_context(known.tables, known.context, known.max_context_tokens)
    return wrap_untrusted("\n\n".join(described)) if described else "(none found)"


def _glossary(known: Known) -> str:
    return wrap_untrusted("\n".join(map(describe_term, known.glossary))) if known.glossary else ""


def _cut(text: str, length: int) -> str:
    return one_line(text, length)
