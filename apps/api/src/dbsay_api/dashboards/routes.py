"""/v1/dashboards, and planning one at /v1/connections/{id}/dashboards/plan (LLD 15.3)."""

from typing import Annotated

from dbsay.dashboards.models import DashboardEdit
from fastapi import APIRouter, Depends, Request
from sqlalchemy import Connection

from dbsay_api.audit import record_audit
from dbsay_api.auth.dependencies import CurrentPrincipal, tenant_connection
from dbsay_api.dashboards.planning import (
    EditRequest,
    PlanOut,
    PlanRequest,
    edit_dashboard,
    plan_dashboard,
)
from dbsay_api.dashboards.records import (
    DashboardOut,
    DashboardSummary,
    NewDashboard,
    SavedDashboard,
    Sharing,
    copy_dashboard,
    create_dashboard,
    delete_dashboard,
    get_dashboard,
    list_dashboards,
    save_dashboard,
    share_dashboard,
)
from dbsay_api.dashboards.run import (
    ChartData,
    RowsBehind,
    RunChart,
    run_chart,
    run_rows_behind,
)
from dbsay_api.limits import check_chart_rate, check_rate
from dbsay_api.services import Services, services

Found = Annotated[Services, Depends(services)]
TenantConnection = Annotated[Connection, Depends(tenant_connection)]


def _address(http: Request) -> str:
    return http.client.host if http.client else "unknown"


def dashboards_router() -> APIRouter:
    router = APIRouter(prefix="/v1", tags=["dashboards"])

    @router.post("/connections/{connection_id}/dashboards/plan")
    def plan(
        connection_id: str,
        asked: PlanRequest,
        principal: CurrentPrincipal,
        found: Found,
        http: Request,
    ) -> PlanOut:
        """Up to five questions to ask first, or the planned charts. Nothing is queried or
        stored. Counts as one question."""
        check_rate(found.buckets, found.settings, principal.user_id, _address(http))
        return plan_dashboard(found, principal, connection_id, asked)

    @router.get("/dashboards")
    def show_all(
        principal: CurrentPrincipal, connection: TenantConnection
    ) -> list[DashboardSummary]:
        """The caller's own dashboards and the shared ones, last changed first."""
        return list_dashboards(connection, principal)

    @router.post("/dashboards", status_code=201)
    def create(
        new: NewDashboard, principal: CurrentPrincipal, connection: TenantConnection
    ) -> DashboardOut:
        return create_dashboard(connection, principal, new)

    @router.get("/dashboards/{dashboard_id}")
    def show(
        dashboard_id: str, principal: CurrentPrincipal, connection: TenantConnection
    ) -> DashboardOut:
        return get_dashboard(connection, principal, dashboard_id)

    @router.put("/dashboards/{dashboard_id}")
    def save(
        dashboard_id: str,
        changed: SavedDashboard,
        principal: CurrentPrincipal,
        connection: TenantConnection,
    ) -> DashboardOut:
        """Replace title, range and charts. 409 `conflict` if `version` is no longer current."""
        return save_dashboard(connection, principal, dashboard_id, changed)

    @router.delete("/dashboards/{dashboard_id}", status_code=204)
    def remove(
        dashboard_id: str, principal: CurrentPrincipal, connection: TenantConnection
    ) -> None:
        delete_dashboard(connection, principal, dashboard_id)
        record_audit(connection, principal, "dashboard.deleted", dashboard_id, {})

    @router.put("/dashboards/{dashboard_id}/sharing")
    def share(
        dashboard_id: str,
        sharing: Sharing,
        principal: CurrentPrincipal,
        connection: TenantConnection,
    ) -> DashboardOut:
        """Show it to the workspace, or stop. Only its maker may. Viewers' own table permissions
        still decide what each chart shows them."""
        shown = share_dashboard(connection, principal, dashboard_id, sharing.shared)
        action = "dashboard.shared" if sharing.shared else "dashboard.unshared"
        record_audit(connection, principal, action, shown.id, {"title": shown.title})
        return shown

    @router.post("/dashboards/{dashboard_id}/copy", status_code=201)
    def copy(
        dashboard_id: str, principal: CurrentPrincipal, connection: TenantConnection
    ) -> DashboardOut:
        """A private copy that belongs to the caller."""
        return copy_dashboard(connection, principal, dashboard_id)

    @router.post("/dashboards/{dashboard_id}/edit")
    def edit(
        dashboard_id: str,
        asked: EditRequest,
        principal: CurrentPrincipal,
        found: Found,
        http: Request,
    ) -> DashboardEdit:
        """The changes a request in plain English makes. Nothing is saved. Counts as one
        question."""
        check_rate(found.buckets, found.settings, principal.user_id, _address(http))
        return edit_dashboard(found, principal, dashboard_id, asked)

    @router.post("/dashboards/{dashboard_id}/charts/{chart_id}/run")
    def run(
        dashboard_id: str,
        chart_id: str,
        asked: RunChart,
        principal: CurrentPrincipal,
        found: Found,
        http: Request,
    ) -> ChartData:
        """Run a saved chart with the caller's own table permissions. Makes no model call."""
        check_chart_rate(found.buckets, found.settings, principal.user_id, _address(http))
        return run_chart(found, principal, dashboard_id, chart_id, asked)

    @router.post("/dashboards/{dashboard_id}/charts/{chart_id}/rows")
    def rows(
        dashboard_id: str,
        chart_id: str,
        asked: RunChart,
        principal: CurrentPrincipal,
        found: Found,
        http: Request,
    ) -> RowsBehind:
        """Up to 100 of the rows a chart adds up."""
        check_chart_rate(found.buckets, found.settings, principal.user_id, _address(http))
        return run_rows_behind(found, principal, dashboard_id, chart_id, asked)

    return router
