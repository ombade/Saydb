"""Stored dashboards: the title, the charts with their SQL, and the date range. Never rows.

A person sees their own dashboards and the ones shared in the workspace (row-level security).
The maker may change one, and an admin may change a shared one. Only the maker shares it.
"""

import json
from collections import Counter
from datetime import date, datetime
from typing import Annotated, Any, Literal, Self
from uuid import UUID, uuid4

from dbsay.dashboards.models import Chart, Period
from dbsay.errors import DbSayError, NotFound, PermissionDenied
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    WithJsonSchema,
    model_validator,
)
from sqlalchemy import Connection, text

from dbsay_api.auth.dependencies import Principal
from dbsay_api.connections.records import ConnectionOut, get_connection
from dbsay_api.connections.threads import one_line
from dbsay_api.errors import InvalidRequest

MAX_CHARTS = 24
MAX_DASHBOARDS = 100  # per person and connection
SELECT = (
    "select d.id::text as id, d.connection_id::text as connection_id, c.name as connection_name,"
    " d.owner_id::text as owner_id, coalesce(u.name, u.github_id) as owner_name,"
    " d.title, d.request, d.shared,"
    " d.range, d.charts, jsonb_array_length(d.charts) as chart_count, d.version,"
    " d.created_at, d.updated_at"
    " from dashboards d join connections c on c.id = d.connection_id"
    " join users u on u.id = d.owner_id"
)


def _title(value: str) -> str:
    title = one_line(value)
    if not title:
        raise ValueError("the title is empty")
    return title


Title = Annotated[str, Field(max_length=120), AfterValidator(_title)]
ChartId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]+$", max_length=40)]


class Conflict(DbSayError):
    """Someone else saved the dashboard after the caller read it."""

    code = "conflict"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# A date as text is ten characters. The limit is for the API schema, which has none for dates.
Day = Annotated[date, WithJsonSchema({"type": "string", "format": "date", "maxLength": 10})]


class DateRange(Strict):
    """A preset, which moves with the calendar, or fixed dates. `end` is the last day included."""

    preset: Period | Literal["custom"] = "all"
    start: Day | None = None
    end: Day | None = None

    @model_validator(mode="after")
    def _dates_only_for_custom(self) -> Self:
        given = self.start is not None or self.end is not None
        if given != (self.preset == "custom"):
            raise ValueError("custom needs a start or an end, and a preset takes neither")
        if self.start and self.end and self.start > self.end:
            raise ValueError("the start is after the end")
        return self


class StoredChart(Chart):
    """A chart and its size: `width` in twelfths of the page, `height` in steps of one card.
    Charts flow in list order, so there are no positions. `colour` is the palette colour of the
    first series, picked by hand; the model never sets it."""

    id: ChartId
    width: int = Field(default=6, ge=3, le=12)
    height: int = Field(default=2, ge=1, le=3)
    colour: int | None = Field(default=None, ge=1, le=8)


class Contents(Strict):
    title: Title
    range: DateRange = Field(default_factory=DateRange)
    charts: list[StoredChart] = Field(max_length=MAX_CHARTS)

    @model_validator(mode="after")
    def _storable(self) -> Self:
        repeated = [name for name, n in Counter(c.id for c in self.charts).items() if n > 1]
        if repeated:
            raise ValueError("two charts have the same id")
        if "\\u0000" in self.model_dump_json():
            raise ValueError("the text has a NUL character")
        return self


class NewDashboard(Contents):
    connection_id: str = Field(max_length=64)
    request: str = Field(default="", max_length=2_000)


class SavedDashboard(Contents):
    """`version` is the one the caller read. A newer one in the database is a conflict."""

    version: int = Field(ge=1)


class Sharing(Strict):
    shared: bool


class DashboardSummary(BaseModel):
    id: str
    title: str
    connection_id: str
    connection_name: str
    owner_name: str
    mine: bool
    can_edit: bool
    shared: bool
    chart_count: int
    updated_at: datetime


class DashboardOut(DashboardSummary):
    request: str
    range: DateRange
    charts: list[StoredChart]
    version: int
    created_at: datetime


def list_dashboards(connection: Connection, principal: Principal) -> list[DashboardSummary]:
    """The caller's own and the shared ones, last changed first."""
    rows = connection.execute(text(f"{SELECT} order by d.updated_at desc, d.id")).mappings()
    return [DashboardSummary.model_validate(_fields(dict(row), principal)) for row in rows]


def get_dashboard(connection: Connection, principal: Principal, dashboard_id: str) -> DashboardOut:
    """Raises NotFound, in the same words for a private one of someone else."""
    try:
        wanted = str(UUID(dashboard_id))
    except ValueError:
        raise NotFound("that dashboard doesn't exist") from None
    row = (
        connection.execute(text(f"{SELECT} where d.id = cast(:id as uuid)"), {"id": wanted})
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise NotFound("that dashboard doesn't exist")
    return DashboardOut.model_validate(_fields(dict(row), principal))


def dashboard_connection(connection: Connection, connection_id: str) -> ConnectionOut:
    """Raises NotFound, and InvalidRequest for MongoDB: a filter is written into the chart's SQL
    (ADR 0010), and a pipeline has none."""
    found = get_connection(connection, connection_id)
    if found.dialect == "mongodb":
        raise InvalidRequest(
            "dashboards don't work on MongoDB databases yet",
            hint="Ask questions about this database instead, or pick a SQL database.",
        )
    return found


def create_dashboard(
    connection: Connection, principal: Principal, new: NewDashboard
) -> DashboardOut:
    """A private dashboard. Its SQL isn't checked here; running a chart checks it every time."""
    connection_id = dashboard_connection(connection, new.connection_id).id
    count = connection.execute(
        text(
            "select count(*) from dashboards"
            " where owner_id = :user and connection_id = cast(:connection as uuid)"
        ),
        {"user": principal.user_id, "connection": connection_id},
    ).scalar_one()
    if count >= MAX_DASHBOARDS:
        raise InvalidRequest(
            f"you have {MAX_DASHBOARDS} dashboards on this database, which is the limit",
            hint="Delete one you no longer use.",
        )
    dashboard_id = str(uuid4())
    connection.execute(
        text(
            "insert into dashboards"
            " (id, tenant_id, owner_id, connection_id, title, request, range, charts)"
            " values (:id, :tenant, :user, :connection, :title, :request,"
            " cast(:range as jsonb), cast(:charts as jsonb))"
        ),
        {
            "id": dashboard_id,
            "tenant": principal.tenant_id,
            "user": principal.user_id,
            "connection": connection_id,
            "request": one_line(new.request),
            **_stored(new),
        },
    )
    return get_dashboard(connection, principal, dashboard_id)


def save_dashboard(
    connection: Connection, principal: Principal, dashboard_id: str, changed: SavedDashboard
) -> DashboardOut:
    """Raises NotFound, PermissionDenied, and Conflict if `version` isn't the stored one."""
    found = editable(connection, principal, dashboard_id)
    saved = connection.execute(
        text(
            "update dashboards set title = :title, range = cast(:range as jsonb),"
            " charts = cast(:charts as jsonb), version = version + 1, updated_at = now()"
            " where id = cast(:id as uuid) and version = :version"
        ),
        {"id": found.id, "version": changed.version, **_stored(changed)},
    )
    if saved.rowcount == 0:
        raise Conflict(
            "this dashboard was changed somewhere else in the meantime",
            hint="Load it again, then repeat your last change.",
        )
    return get_dashboard(connection, principal, found.id)


def share_dashboard(
    connection: Connection, principal: Principal, dashboard_id: str, shared: bool
) -> DashboardOut:
    found = get_dashboard(connection, principal, dashboard_id)
    if not found.mine:
        raise PermissionDenied("only the person who made a dashboard can share it or stop sharing")
    connection.execute(
        text("update dashboards set shared = :shared where id = cast(:id as uuid)"),
        {"id": found.id, "shared": shared},
    )
    return get_dashboard(connection, principal, found.id)


def copy_dashboard(connection: Connection, principal: Principal, dashboard_id: str) -> DashboardOut:
    """A private copy that belongs to the caller."""
    found = get_dashboard(connection, principal, dashboard_id)
    return create_dashboard(
        connection,
        principal,
        NewDashboard(
            connection_id=found.connection_id,
            title=f"Copy of {found.title}"[:120],
            request=found.request,
            range=found.range,
            charts=found.charts,
        ),
    )


def delete_dashboard(connection: Connection, principal: Principal, dashboard_id: str) -> None:
    found = editable(connection, principal, dashboard_id)
    connection.execute(
        text("delete from dashboards where id = cast(:id as uuid)"), {"id": found.id}
    )


def editable(connection: Connection, principal: Principal, dashboard_id: str) -> DashboardOut:
    """The dashboard, if the caller may change it. Raises NotFound and PermissionDenied."""
    found = get_dashboard(connection, principal, dashboard_id)
    if not found.can_edit:
        raise PermissionDenied(
            "only the person who made this dashboard and admins can change it",
            hint="Copy it and change the copy.",
        )
    return found


def _fields(row: dict[str, Any], principal: Principal) -> dict[str, Any]:
    mine = row["owner_id"] == principal.user_id
    return {**row, "mine": mine, "can_edit": mine or principal.role == "admin"}


def _stored(contents: Contents) -> dict[str, str]:
    charts = [chart.model_dump(mode="json") for chart in contents.charts]
    return {
        "title": contents.title,
        "range": contents.range.model_dump_json(),
        "charts": json.dumps(charts),
    }
