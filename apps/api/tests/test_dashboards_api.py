"""Dashboards through the API on Pagila: the form and the plan, storing and sharing, running
charts with filters, and whose permissions count. The model is a replay file's."""

import dataclasses
import os
import time
from collections.abc import Iterator
from itertools import count
from typing import Any

import pytest
from dbsay.config import LLMConfig
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.security.crypto import LocalKeyProvider
from dbsay_api.app import create_app
from dbsay_api.databases import LocalOpener
from dbsay_api.migrate import upgrade
from dbsay_api.platform_db import engine_for, tenant_transaction
from dbsay_api.replay import Entry, ReplayLLMClient
from dbsay_api.services import Services
from dbsay_api.settings import ApiSettings
from dbsay_api.worker.ingestion import INGEST, Ingestion
from dbsay_api.worker.jobs import JobRunners
from fastapi.testclient import TestClient
from platform_urls import PlatformUrls
from pydantic import SecretStr
from sqlalchemy import Engine, text
from worker_support import local_egress, pagila_dsn

pytestmark = pytest.mark.integration

HEADERS = {"x-requested-with": "dbsay"}
KEYS = LocalKeyProvider(os.urandom(32))
_people = count(61000)
PAID = "public.payment.payment_date"
TOTAL = {
    "id": "total",
    "title": "Total revenue",
    "kind": "number",
    "sql": "select sum(p.amount) as revenue from payment p",
    "y": ["revenue"],
    "date_column": PAID,
    "format": "money",
}
MONTHLY = {
    "id": "monthly",
    "title": "Revenue by month",
    "kind": "line",
    "sql": "select date_trunc('month', p.payment_date)::date as month, sum(p.amount) as revenue"
    " from payment p group by 1 order by 1",
    "x": "month",
    "y": ["revenue"],
}
CATEGORIES = {
    "id": "categories",
    "title": "Films by category",
    "kind": "bar",
    "sql": "select c.name as category, count(*) as films from category c"
    " join film_category fc on fc.category_id = c.category_id group by c.name order by 2 desc",
    "x": "category",
    "y": ["films"],
}
STAFF = {
    "id": "staff",
    "title": "Staff",
    "kind": "number",
    "sql": "select count(*) as people from staff",
    "y": ["people"],
}
CHARTS = [TOTAL, MONTHLY, CATEGORIES, STAFF]
PLANNED = [
    {"date_column": None, **{key: value for key, value in chart.items() if key != "id"}}
    for chart in CHARTS
]
ENTRIES = [
    Entry(
        question="Sales for the CEO",
        dashboard_form=[
            {
                "question": f"Question {number}?",
                "options": ["By category", "By store"],
                "suggested": "By store",
            }
            for number in range(7)
        ],
        dashboard={"title": "Sales", "charts": PLANNED, "period": "last_12_months"},
        dashboard_edit={
            "edits": [
                {"action": "remove", "target": "monthly"},
                {"action": "add", "chart": PLANNED[0]},
            ],
            "note": "Removes the months.",
        },
    )
]


@dataclasses.dataclass
class Team:
    admin: TestClient
    analyst: TestClient
    tenant: str
    pagila: str


def settings_with(**changes: Any) -> ApiSettings:
    return ApiSettings.model_validate(
        {"jwt_secret": SecretStr("s" * 40), "test_login": True, **changes}
    )


@pytest.fixture(scope="module")
def engine(platform_database: PlatformUrls) -> Iterator[Engine]:
    upgrade(platform_database.owner)
    engine = engine_for(platform_database.app)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def services(engine: Engine) -> Services:
    embedder = FakeEmbedder()
    opener = LocalOpener(KEYS, local_egress())
    return Services(
        settings=settings_with(charts_per_minute_user=10_000, charts_per_minute_address=10_000),
        engine=engine,
        keys=KEYS,
        databases=opener,
        jobs=JobRunners(engine, {INGEST: Ingestion(opener, engine, embedder)}, None),
        embedder=embedder,
        llm=ReplayLLMClient(ENTRIES),
        llm_config=LLMConfig(
            base_url="https://llm.invalid/v1", api_key=SecretStr("none"), model="replay"
        ),
    )


def sign_in(services: Services) -> TestClient:
    client = TestClient(create_app(services=services), headers=HEADERS)
    person = next(_people)
    signed = client.post("/v1/auth/test-login", json={"github_id": person, "login": f"p{person}"})
    assert signed.status_code == 200, signed.text
    return client


@pytest.fixture(scope="module")
def team(engine: Engine, services: Services) -> Team:
    """An admin, and an analyst who may read every Pagila table except public.staff."""
    admin, analyst = sign_in(services), sign_in(services)
    tenant = str(admin.get("/v1/me").json()["tenant_id"])
    user = analyst.get("/v1/me").json()["user_id"]
    with tenant_transaction(engine, tenant) as connection:
        connection.execute(
            text("insert into memberships (tenant_id, user_id, role) values (:t, :u, 'analyst')"),
            {"t": tenant, "u": user},
        )
    assert analyst.post("/v1/auth/tenant", json={"tenant_id": tenant}).status_code == 200
    created = admin.post("/v1/connections", json={"name": "pagila", "read_dsn": pagila_dsn("read")})
    assert created.status_code == 201, created.text
    pagila = str(created.json()["id"])
    body = {"schemas": ["public"], "confirm": True}
    job = admin.post(f"/v1/connections/{pagila}/ingest", json=body).json()["job"]
    deadline = time.monotonic() + 180
    while (state := admin.get(f"/v1/jobs/{job['id']}").json())["state"] in {"queued", "running"}:
        assert time.monotonic() < deadline
        time.sleep(0.1)
    assert state["state"] == "done", state["error"]
    schema = admin.get(f"/v1/connections/{pagila}/schema").json()
    tables = [table["ref"] for table in schema["tables"] if table["ref"] != "public.staff"]
    admin.put(
        f"/v1/connections/{pagila}/permissions", json={"user_id": user, "tables": tables}
    ).raise_for_status()
    return Team(admin, analyst, tenant, pagila)


def make(client: TestClient, team: Team, **changes: Any) -> dict[str, Any]:
    body = {"connection_id": team.pagila, "title": "Sales", "charts": CHARTS, **changes}
    made = client.post("/v1/dashboards", json=body)
    assert made.status_code == 201, made.text
    found: dict[str, Any] = made.json()
    return found


def run(client: TestClient, dashboard: str, chart: str, **asked: Any) -> Any:
    return client.post(f"/v1/dashboards/{dashboard}/charts/{chart}/run", json=asked)


def figures(client: TestClient, dashboard: str, chart: str, **asked: Any) -> list[Any]:
    response = run(client, dashboard, chart, **asked)
    assert response.status_code == 200, response.text
    rows: list[Any] = response.json()["rows"]
    return rows


def code_of(response: Any) -> str:
    return str(response.json()["error"]["code"])


def plan(client: TestClient, team: Team, **changes: Any) -> Any:
    body = {"request": "Sales for the CEO", **changes}
    return client.post(f"/v1/connections/{team.pagila}/dashboards/plan", json=body)


def test_the_form_has_five_questions_at_most_and_comes_once(team: Team):
    asked = plan(team.admin, team).json()

    assert asked["kind"] == "form"
    assert len(asked["form"]["questions"]) == 5
    answers = [{"question": "Question 1?", "answer": "By store"}]
    for body in ({"answers": answers}, {"skip_questions": True}):
        planned = plan(team.admin, team, **body).json()
        assert planned["kind"] == "plan"
        assert [chart["title"] for chart in planned["plan"]["charts"]] == [
            chart["title"] for chart in CHARTS
        ]
        assert planned["plan"]["period"] == "last_12_months"


def test_six_answers_are_refused(team: Team):
    answers = [{"question": f"Q{number}", "answer": "x"} for number in range(6)]

    assert plan(team.admin, team, answers=answers).status_code == 422


def test_a_plan_leaves_out_what_the_caller_may_not_read(team: Team):
    planned = plan(team.analyst, team, skip_questions=True).json()["plan"]

    assert "Staff" not in [chart["title"] for chart in planned["charts"]]
    assert [item["title"] for item in planned["left_out"]] == ["Staff"]


def test_planning_counts_as_a_question_and_running_does_not(team: Team, engine: Engine):
    def used() -> tuple[int, int]:
        with tenant_transaction(engine, team.tenant) as connection:
            row = connection.execute(text("select questions, llm_calls from usage_daily")).one()
        return row.questions, row.llm_calls

    dashboard = make(team.admin, team)["id"]
    before = used()
    plan(team.admin, team, skip_questions=True)
    planned = used()
    figures(team.admin, dashboard, "total")

    assert (planned[0] - before[0], planned[1] - before[1]) == (1, 1)
    assert used() == planned


def test_a_chart_runs_and_says_what_a_click_would_filter(team: Team):
    dashboard = make(team.admin, team)["id"]

    body = run(team.admin, dashboard, "monthly").json()

    assert body["columns"] == [
        {"name": "month", "column": PAID, "unit": "month"},
        {"name": "revenue", "column": None, "unit": None},
    ]
    assert body["range_applied"] is None
    assert body["has_rows_behind"] is True


def test_a_date_range_and_a_clicked_month_agree(team: Team):
    dashboard = make(team.admin, team)["id"]
    months = figures(team.admin, dashboard, "monthly")
    month, revenue = months[1]
    last_day = {"02": "28", "03": "31", "04": "30", "05": "31", "06": "30"}[month[5:7]]

    by_range = figures(
        team.admin, dashboard, "total", range={"start": month, "end": f"{month[:8]}{last_day}"}
    )
    by_click = figures(
        team.admin,
        dashboard,
        "total",
        filters=[{"column": PAID, "unit": "month", "start": month}],
    )

    assert len(months) > 2
    assert by_range == by_click == [[revenue]]
    # The date column wasn't given for this chart, so it comes from its date_trunc.
    ranged = run(team.admin, dashboard, "monthly", range={"start": month, "end": month}).json()
    assert ranged["range_applied"] is True


def test_a_clicked_value_narrows_only_charts_that_lead_to_its_table(team: Team):
    dashboard = make(team.admin, team)["id"]
    clicked = [{"column": "public.category.name", "values": ["Action"]}]

    narrowed = run(team.admin, dashboard, "categories", filters=clicked).json()
    linked = run(team.admin, dashboard, "total", filters=clicked).json()
    other = run(team.admin, dashboard, "staff", filters=clicked).json()

    assert [row[0] for row in narrowed["rows"]] == ["Action"]
    assert narrowed["narrowed_by"] == ["public.category.name"]
    # A payment leads to one rental, copy and film, and the film to its categories.
    assert linked["narrowed_by"] == ["public.category.name"]
    assert linked["rows"] != figures(team.admin, dashboard, "total")
    assert other["narrowed_by"] == []
    assert other["rows"] == figures(team.admin, dashboard, "staff")


def test_a_clicked_value_reaches_a_linked_table(team: Team):
    copies = {
        "id": "copies",
        "title": "Copies",
        "kind": "number",
        "sql": "select count(*) as copies from inventory",
        "y": ["copies"],
        "colour": 5,
    }
    by_category = {
        **copies,
        "id": "by_category",
        "sql": "select count(*) as copies from inventory i"
        " join film_category fc on fc.film_id = i.film_id"
        " join category c on c.category_id = fc.category_id where c.name = 'Action'",
    }
    made = make(team.admin, team, charts=[copies, by_category])
    clicked = [{"column": "public.category.name", "values": ["Action"]}]

    body = run(team.admin, made["id"], "copies", filters=clicked).json()
    behind = team.admin.post(
        f"/v1/dashboards/{made['id']}/charts/copies/rows", json={"filters": clicked}
    )

    assert made["charts"][0]["colour"] == 5
    assert body["narrowed_by"] == ["public.category.name"]
    assert body["rows"] == figures(team.admin, made["id"], "by_category")
    assert body["rows"] != figures(team.admin, made["id"], "copies")
    assert behind.status_code == 200, behind.text
    assert "category" in behind.json()["sql"]


def test_filter_text_never_becomes_sql(team: Team):
    dashboard = make(team.admin, team)["id"]
    hostile = "x' or '1'='1"
    filters = [{"column": "public.category.name", "values": [hostile]}]

    body = run(team.admin, dashboard, "categories", filters=filters).json()

    assert body["rows"] == []
    assert "'x'' or ''1''=''1'" in body["sql"]


@pytest.mark.parametrize(
    "asked",
    [
        {"filters": [{"column": "public.category.nothing", "values": ["x"]}]},
        {"filters": [{"column": "public.payment.staff_id", "values": ["one"]}]},
        {"filters": [{"column": PAID, "unit": "month"}]},
        {"filters": [{"column": PAID, "unit": "year", "start": "9999-01-01"}]},
        {"range": {}},
    ],
)
def test_a_filter_that_makes_no_sense_is_422(team: Team, asked: dict[str, Any]):
    response = run(team.admin, make(team.admin, team)["id"], "total", **asked)

    assert (response.status_code, code_of(response)) == (422, "invalid_request")


def test_the_rows_behind_a_value(team: Team):
    dashboard = make(team.admin, team)["id"]
    month = figures(team.admin, dashboard, "monthly")[1][0]
    asked = {"filters": [{"column": PAID, "unit": "month", "start": month}]}

    response = team.admin.post(f"/v1/dashboards/{dashboard}/charts/monthly/rows", json=asked)

    body = response.json()
    assert response.status_code == 200, response.text
    assert (len(body["rows"]), body["truncated"]) == (100, True)
    dates = body["columns"].index("payment_date")
    assert {row[dates][:7] for row in body["rows"]} == {month[:7]}


def test_a_shared_dashboard_runs_with_the_viewers_permissions(team: Team, engine: Engine):
    dashboard = make(team.admin, team)["id"]
    url = f"/v1/dashboards/{dashboard}"
    assert code_of(team.analyst.get(url)) == "not_found"
    assert run(team.analyst, dashboard, "total").status_code == 404

    team.admin.put(f"{url}/sharing", json={"shared": True}).raise_for_status()

    seen = team.analyst.get(url).json()
    assert (seen["mine"], seen["can_edit"], seen["shared"]) == (False, False, True)
    assert figures(team.analyst, dashboard, "total") == figures(team.admin, dashboard, "total")
    refused = run(team.analyst, dashboard, "staff")
    assert (refused.status_code, code_of(refused)) == (422, "guard_rejected")
    assert refused.json()["error"]["details"]["rule"] == "table"
    with tenant_transaction(engine, team.tenant) as connection:
        entry = connection.execute(
            text(
                "select details from audit_log where action = 'dashboard.run'"
                " order by id desc limit 1"
            )
        ).scalar_one()
    assert entry == {
        "dashboard": dashboard, "chart": "staff", "outcome": "refused", "rule": "table"
    }  # fmt: skip


def test_viewers_copy_and_admins_edit_what_is_shared(team: Team):
    made = make(team.analyst, team, charts=[TOTAL])
    url = f"/v1/dashboards/{made['id']}"
    change = {"title": "Renamed", "charts": [TOTAL], "version": 1}
    assert team.admin.put(url, json=change).status_code == 404  # private, also to an admin

    team.analyst.put(f"{url}/sharing", json={"shared": True}).raise_for_status()

    assert team.admin.put(url, json=change).json()["title"] == "Renamed"
    sharing = team.admin.put(f"{url}/sharing", json={"shared": False})
    assert code_of(sharing) == "permission_denied"

    shared = make(team.admin, team)
    team.admin.put(f"/v1/dashboards/{shared['id']}/sharing", json={"shared": True})
    theirs = f"/v1/dashboards/{shared['id']}"
    assert team.analyst.put(theirs, json=change).status_code == 403
    assert team.analyst.delete(theirs).status_code == 403
    copy = team.analyst.post(f"{theirs}/copy")
    assert copy.status_code == 201
    assert (copy.json()["title"], copy.json()["mine"], copy.json()["shared"]) == (
        "Copy of Sales",
        True,
        False,
    )


def test_a_stale_save_is_a_conflict(team: Team):
    made = make(team.admin, team)
    url = f"/v1/dashboards/{made['id']}"
    change = {"title": "One", "charts": [TOTAL], "version": made["version"]}
    saved = team.admin.put(url, json=change).json()

    again = team.admin.put(url, json={**change, "title": "Two"})

    assert saved["version"] == made["version"] + 1
    assert (again.status_code, code_of(again)) == (409, "conflict")
    assert team.admin.get(url).json()["title"] == "One"


@pytest.mark.parametrize(
    "change",
    [
        {"charts": [TOTAL, TOTAL]},
        {"charts": [{**TOTAL, "id": f"c{number}"} for number in range(25)]},
        {"charts": [{**TOTAL, "sql": "select '\0'"}]},
        {"charts": [{**TOTAL, "width": 13}]},
        {"title": "  "},
        {"range": {"preset": "custom"}},
        {"range": {"preset": "all", "start": "2022-01-01"}},
    ],
)
def test_what_can_not_be_stored_is_refused(team: Team, change: dict[str, Any]):
    body = {"connection_id": team.pagila, "title": "Sales", "charts": [TOTAL], **change}

    assert team.admin.post("/v1/dashboards", json=body).status_code == 422


def test_sql_that_changes_data_is_refused_when_it_runs(team: Team):
    bad = {**TOTAL, "sql": "delete from payment returning amount as revenue"}

    response = run(team.admin, make(team.admin, team, charts=[bad])["id"], "total")

    assert code_of(response) == "guard_rejected"


def test_changes_in_words_are_proposed_not_saved(team: Team):
    made = make(team.admin, team)
    url = f"/v1/dashboards/{made['id']}"

    changed = team.admin.post(
        f"{url}/edit", json={"request": "Sales for the CEO", "charts": made["charts"]}
    )

    assert changed.status_code == 200, changed.text
    assert [(item["action"], item["target"]) for item in changed.json()["edits"]] == [
        ("remove", "monthly"),
        ("add", None),
    ]
    assert team.admin.get(url).json()["version"] == made["version"]


def test_list_delete_and_other_workspaces(team: Team, services: Services):
    made = make(team.admin, team, title="To delete")
    stranger = sign_in(services)
    url = f"/v1/dashboards/{made['id']}"
    team.admin.put(f"{url}/sharing", json={"shared": True}).raise_for_status()

    assert made["id"] in [item["id"] for item in team.admin.get("/v1/dashboards").json()]
    assert stranger.get("/v1/dashboards").json() == []
    assert stranger.get(url).status_code == stranger.delete(url).status_code == 404
    assert team.admin.delete(url).status_code == 204
    assert team.admin.get(url).status_code == 404


def test_charts_have_a_rate_limit_of_their_own(team: Team, services: Services):
    dashboard = make(team.admin, team)["id"]
    limited = Services(
        **{
            field.name: getattr(services, field.name)
            for field in dataclasses.fields(Services)
            if field.name not in {"settings", "buckets"}
        },
        settings=settings_with(charts_per_minute_user=1),
    )
    client = TestClient(create_app(services=limited), headers=HEADERS, cookies=team.admin.cookies)

    assert run(client, dashboard, "total").status_code == 200
    assert code_of(run(client, dashboard, "total")) == "rate_limited"
    sql = client.post(f"/v1/connections/{team.pagila}/sql", json={"sql": TOTAL["sql"]})
    assert sql.status_code == 200
