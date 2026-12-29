"""Scoring a planned dashboard: a figure counts by its values, not by its chart."""

from decimal import Decimal

import pytest
from dbsay.adapters.base import ReadResult
from dbsay.dashboards import Chart
from dbsay.errors import QueryFailed
from dbsay.evals.dashboards import score_plan, shows, summary
from dbsay.evals.dataset import load_dashboard_cases
from dbsay.evals.models import DashboardCase, Figure

pytestmark = pytest.mark.unit


def result(*rows: tuple[object, ...]) -> ReadResult:
    width = len(rows[0]) if rows else 1
    return ReadResult(tuple(f"c{n}" for n in range(width)), list(rows), False, 1.0)


GOLD = result(("Action", Decimal("10.50")), ("Drama", Decimal("7.00")))


def test_a_figure_may_come_in_any_order_with_other_columns():
    assert shows(result((3, 7.0, "Drama"), (5, 10.5, "Action")), GOLD)


@pytest.mark.parametrize(
    "chart",
    [
        result(("Action", 10.5)),
        result(("Action", 7.0), ("Drama", 10.5)),
        result(("Action", 10.5), ("Drama", 7.1)),
        result((10.5,), (7.0,)),
    ],
)
def test_other_rows_or_values_are_not_the_figure(chart: ReadResult):
    assert not shows(chart, GOLD)


def test_a_chart_that_fails_is_counted_and_the_rest_still_scored():
    case = DashboardCase(
        id="db-1",
        db="pagila",
        request="Sales",
        asks=True,
        figures=(Figure(name="total", sql="gold total"), Figure(name="films", sql="gold films")),
    )

    def read(sql: str) -> ReadResult:
        if sql == "broken":
            raise QueryFailed("the query failed")
        return result((1000,)) if "films" in sql else result((67416.51,))

    charts = [
        Chart(title="Total", kind="number", sql="select total", y=("c0",)),
        Chart(title="Films", kind="number", sql="broken", y=("c0",)),
    ]
    score = score_plan(case, charts, read, asked=False)

    assert (score.found, score.missing) == (("total",), ("films",))
    assert score.failed == ("Films: query_failed",)
    assert not score.asked_as_expected
    text = summary([score], "a-model")
    assert "Figures found: 50% (1/2)" in text
    assert "Charts that ran: 50% (1/2)" in text


def test_the_set_has_requests_with_and_without_questions():
    cases = load_dashboard_cases().cases

    assert len(cases) == 10
    assert sum(case.asks for case in cases) == 3
    # The form comes once: its answers have to be there, and only there.
    assert all(bool(case.answers) == case.asks for case in cases)
