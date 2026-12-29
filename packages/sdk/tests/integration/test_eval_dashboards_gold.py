"""The figures of the dashboard requests have to be right before a planner is scored on them."""

import pytest
from dbsay.adapters.base import ReadLimits, ReadResult
from dbsay.adapters.sql.common import run_read
from dbsay.adapters.sql.introspect_pg import introspect_postgres
from dbsay.dashboards import Chart
from dbsay.evals.dashboards import score_plan
from dbsay.evals.dataset import load_dashboard_cases
from dbsay.evals.local import connect_postgres, load_settings
from dbsay.evals.models import DashboardCase
from dbsay.guard import GuardContext, check
from dbsay.guard.fanout import KeyFacts

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def context() -> GuardContext:
    with connect_postgres(load_settings(), "pagila") as connection:
        tables = list(introspect_postgres(connection, ["public"]))
    return GuardContext(
        tables={table.ref: {c.name: c.data_type for c in table.columns} for table in tables},
        default_schema="public",
        key_facts=KeyFacts.from_tables(tables),
    )


@pytest.mark.parametrize("case", load_dashboard_cases().cases, ids=lambda case: case.id)
def test_a_dashboard_of_the_gold_queries_scores_everything(
    case: DashboardCase, context: GuardContext
):
    def read(sql: str) -> ReadResult:
        decision = check(sql, context)
        assert decision.guarded is not None, decision.reasons
        with connect_postgres(load_settings(), "pagila") as connection:
            return run_read(connection, decision.guarded, ReadLimits(row_cap=10_000))

    charts = [Chart(title=figure.name, kind="table", sql=figure.sql) for figure in case.figures]
    score = score_plan(case, charts, read, asked=case.asks)

    assert (score.missing, score.failed) == ((), ())
    assert all(read(figure.sql).rows for figure in case.figures)
