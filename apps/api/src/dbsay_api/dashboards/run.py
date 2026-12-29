"""Run one chart of a dashboard, or the rows behind a value in it (LLD 15.3).

The same path as typed SQL: the guard with the viewer's own tables, then the read credential.
Filters are added to the parsed statement by the SDK, and the result is checked again.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Annotated, Any

from dbsay.adapters.base import ReadResult
from dbsay.dashboards.models import Chart
from dbsay.dashboards.narrow import (
    MAX_VALUES,
    BadFilter,
    ColumnRange,
    ColumnValues,
    Filter,
    Unit,
    narrow,
    outputs,
    rows_behind,
)
from dbsay.errors import DbSayError, NotFound
from dbsay.guard import GuardedQuery, check
from dbsay.types import ResultWarning
from pydantic import BaseModel, ConfigDict, Field

from dbsay_api.audit import record_audit
from dbsay_api.auth.dependencies import Principal, engine_of
from dbsay_api.connections.sql_editor import (
    Editor,
    SqlRefused,
    cell,
    open_editor,
    result_warnings,
    run_details,
    run_guarded,
)
from dbsay_api.dashboards.records import Day, get_dashboard
from dbsay_api.errors import InvalidRequest
from dbsay_api.platform_db import tenant_transaction
from dbsay_api.services import Services

DASHBOARD_RUN = "dashboard.run"  # the audit action
MAX_ROWS_BEHIND = 100


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Between(Strict):
    """Whole days, both included."""

    start: Day | None = None
    end: Day | None = None


class ClickedValue(Strict):
    """What a click on a chart filters by: a column's values, or with `unit` the span of time
    that begins on `start`."""

    column: str = Field(max_length=300)
    values: list[Annotated[str, Field(max_length=2_000)] | int | float | bool | None] = Field(
        default=[], max_length=MAX_VALUES
    )
    unit: Unit | None = None
    start: Day | None = None


class RunChart(Strict):
    range: Between | None = None
    filters: list[ClickedValue] = Field(default=[], max_length=10)


class ChartColumn(BaseModel):
    """With `column`, clicking a value can filter by it."""

    name: str
    column: str | None
    unit: Unit | None


class ChartData(BaseModel):
    """`narrowed_by` holds the columns whose filters this chart follows, `range_applied` whether
    the date range did; None means no range was asked for."""

    columns: list[ChartColumn]
    rows: list[list[Any]]
    truncated: bool
    sql: str
    elapsed_ms: int
    warnings: list[ResultWarning]
    range_applied: bool | None
    narrowed_by: list[str]
    has_rows_behind: bool


class RowsBehind(BaseModel):
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool
    sql: str


def run_chart(
    found: Services, principal: Principal, dashboard_id: str, chart_id: str, asked: RunChart
) -> ChartData:
    """Raises NotFound, SqlRefused when the viewer may not read a table, InvalidRequest for a
    filter that makes no sense, and what a read raises."""
    chart, editor = _open(found, principal, dashboard_id, chart_id)
    run = _Run(found, principal, editor, dashboard_id, chart_id)
    # First as it is, so a table the viewer may not read is refused before anything else is said.
    run.check(chart.sql)
    sql, date_column, applied = _narrowed(chart, chart.sql, asked, editor)
    guarded = run.check(sql)
    result = run.read(guarded)
    shape = {item.name: item for item in outputs(chart.sql, editor.context)}
    return ChartData(
        columns=[
            ChartColumn(
                name=name,
                column=shape[name].column if name in shape else None,
                unit=shape[name].unit if name in shape else None,
            )
            for name in result.columns
        ],
        rows=[[cell(value) for value in row] for row in result.rows],
        truncated=result.truncated,
        sql=guarded.sql,
        elapsed_ms=round(result.elapsed_ms),
        warnings=result_warnings(guarded, result, editor.catalog),
        range_applied=None if asked.range is None else date_column in applied,
        narrowed_by=sorted(applied & {item.column for item in asked.filters}),
        has_rows_behind=rows_behind(chart.sql, editor.context, 1) is not None,
    )


def run_rows_behind(
    found: Services, principal: Principal, dashboard_id: str, chart_id: str, asked: RunChart
) -> RowsBehind:
    """At most 100 of the rows the chart adds up, with the same filters."""
    chart, editor = _open(found, principal, dashboard_id, chart_id)
    run = _Run(found, principal, editor, dashboard_id, chart_id)
    run.check(chart.sql)
    rows = rows_behind(chart.sql, editor.context, MAX_ROWS_BEHIND + 1)
    if rows is None:
        raise InvalidRequest("this chart combines several queries, so it has no rows to list")
    # The filters come second: one that follows links adds subqueries, and then the statement
    # would no longer be the plain SELECT that rows_behind needs.
    sql, _, _ = _narrowed(chart, rows, asked, editor)
    guarded = run.check(sql)
    result = run.read(guarded)
    return RowsBehind(
        columns=list(result.columns),
        rows=[[cell(value) for value in row] for row in result.rows[:MAX_ROWS_BEHIND]],
        truncated=len(result.rows) > MAX_ROWS_BEHIND,
        sql=guarded.sql,
    )


def _open(
    found: Services, principal: Principal, dashboard_id: str, chart_id: str
) -> tuple[Chart, Editor]:
    with tenant_transaction(engine_of(found), principal.tenant_id, principal.user_id) as connection:
        dashboard = get_dashboard(connection, principal, dashboard_id)
    chart = next((item for item in dashboard.charts if item.id == chart_id), None)
    if chart is None:
        raise NotFound("that chart isn't on the dashboard")
    return chart, open_editor(found, principal, dashboard.connection_id)


def _narrowed(
    chart: Chart, sql: str, asked: RunChart, editor: Editor
) -> tuple[str, str | None, frozenset[str]]:
    """`sql` with the filters in it, the chart's date column, and which filters it took."""
    date_column = chart.date_column or next(
        (item.column for item in outputs(chart.sql, editor.context) if item.unit), None
    )
    try:
        filters = [_filter(item) for item in asked.filters]
        if asked.range is not None and date_column is not None:
            filters.append(_days(date_column, asked.range))
        narrowed = narrow(sql, filters, editor.context)
    except (ValueError, OverflowError) as error:
        raise InvalidRequest(f"the filter can't be used: {error}") from None
    return narrowed.sql, date_column, narrowed.applied


def _filter(item: ClickedValue) -> Filter:
    if item.unit is None:
        return ColumnValues(item.column, tuple(item.values))
    if item.start is None:
        raise BadFilter("a span of time needs a start")
    return ColumnRange(item.column, item.start, _span_end(item.start, item.unit))


def _days(column: str, days: Between) -> ColumnRange:
    end = days.end + timedelta(days=1) if days.end is not None else None
    return ColumnRange(column, days.start, end)


def _span_end(start: date, unit: Unit) -> date:
    if unit == "day":
        return start + timedelta(days=1)
    if unit == "week":
        return start + timedelta(weeks=1)
    months = {"month": 1, "quarter": 3, "year": 12}[unit]
    years, month = divmod(start.month - 1 + months, 12)
    return start.replace(year=start.year + years, month=month + 1, day=1)


@dataclass(frozen=True)
class _Run:
    """One request to run a chart. Each check that refuses and each read leaves an audit entry,
    without the SQL or the filter values."""

    found: Services
    principal: Principal
    editor: Editor
    dashboard_id: str
    chart_id: str

    def check(self, sql: str) -> GuardedQuery:
        decision = check(sql, self.editor.context)
        if decision.guarded is None:
            refused = SqlRefused(decision)
            self._record({"outcome": "refused", "rule": refused.rule})
            raise refused
        return decision.guarded

    def read(self, guarded: GuardedQuery) -> ReadResult:
        outcome, result = "internal_error", None
        try:
            result = run_guarded(self.editor, guarded)
            outcome = "ok"
        except DbSayError as error:
            outcome = error.code
            raise
        finally:
            self._record(run_details(guarded, outcome, result))
        return result

    def _record(self, details: dict[str, Any]) -> None:
        subject = {"dashboard": self.dashboard_id, "chart": self.chart_id}
        with tenant_transaction(
            engine_of(self.found), self.principal.tenant_id, self.principal.user_id
        ) as connection:
            record_audit(
                connection,
                self.principal,
                DASHBOARD_RUN,
                self.editor.connection_id,
                {**subject, **details},
            )
