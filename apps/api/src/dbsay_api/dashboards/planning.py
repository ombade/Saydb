"""Plan a dashboard, or changes to one, with the model (LLD 15.3).

Counts as one question against the limits. Tokens are counted from the trace, also when the
planning failed, because they were used.
"""

from collections.abc import Callable
from typing import Literal

from dbsay import DbSay
from dbsay.dashboards.models import (
    MAX_QUESTIONS,
    Chart,
    DashboardEdit,
    DashboardPlan,
    Form,
    FormAnswer,
)
from dbsay.dashboards.planner import CurrentChart
from dbsay.ids import new_id
from dbsay.models import TableRef
from pydantic import BaseModel, Field

from dbsay_api.auth.dependencies import Principal, engine_of
from dbsay_api.connections.ask import (
    Timezoned,
    count_usage,
    open_client,
    question_access,
    table_refs,
)
from dbsay_api.dashboards.records import StoredChart, dashboard_connection, editable
from dbsay_api.limits import reserve_question, utc_day
from dbsay_api.platform_db import tenant_transaction
from dbsay_api.services import Services


class PlanRequest(Timezoned):
    """Answers go back with the same request. With answers, or `skip_questions`, the reply is a
    plan and never another form."""

    request: str = Field(min_length=1, max_length=2_000)
    answers: list[FormAnswer] = Field(default=[], max_length=MAX_QUESTIONS)
    skip_questions: bool = False


class EditRequest(Timezoned):
    """`charts` are the ones on the page, which may be newer than the saved ones."""

    request: str = Field(min_length=1, max_length=2_000)
    charts: list[StoredChart] = Field(max_length=24)


class PlanOut(BaseModel):
    """Either `form` or `plan` is set, as `kind` says."""

    kind: Literal["form", "plan"]
    form: Form | None = None
    plan: DashboardPlan | None = None


def plan_dashboard(
    found: Services, principal: Principal, connection_id: str, asked: PlanRequest
) -> PlanOut:
    planned = _with_client(
        found,
        principal,
        connection_id,
        lambda client, tables, trace_id: client.plan_dashboard(
            asked.request,
            answers=asked.answers,
            skip_questions=asked.skip_questions,
            timezone=asked.timezone,
            caller=principal.user_id,
            allowed_tables=tables,
            trace_id=trace_id,
        ),
    )
    if isinstance(planned, Form):
        return PlanOut(kind="form", form=planned)
    return PlanOut(kind="plan", plan=planned)


def edit_dashboard(
    found: Services, principal: Principal, dashboard_id: str, asked: EditRequest
) -> DashboardEdit:
    """Raises PermissionDenied for someone who may not change the dashboard."""
    with tenant_transaction(engine_of(found), principal.tenant_id, principal.user_id) as connection:
        dashboard = editable(connection, principal, dashboard_id)
    fields = set(Chart.model_fields)
    current = [
        CurrentChart(chart.id, Chart.model_validate(chart.model_dump(include=fields)))
        for chart in asked.charts
    ]
    return _with_client(
        found,
        principal,
        dashboard.connection_id,
        lambda client, tables, trace_id: client.edit_dashboard(
            asked.request,
            current,
            timezone=asked.timezone,
            caller=principal.user_id,
            allowed_tables=tables,
            trace_id=trace_id,
        ),
    )


def _with_client[Result](
    found: Services,
    principal: Principal,
    connection_id: str,
    work: Callable[[DbSay, frozenset[TableRef] | None, str], Result],
) -> Result:
    engine = engine_of(found)
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        dashboard_connection(connection, connection_id)
        access = question_access(found, connection, principal, connection_id)
    asking = open_client(found, principal, access)
    trace_id = new_id()
    try:
        reserve_question(engine, principal.tenant_id, found.settings, utc_day(found.clock()))
        try:
            return work(asking.client, table_refs(access.visible), trace_id)
        finally:
            count_usage(found, principal, asking.store, trace_id)
    finally:
        asking.close()
