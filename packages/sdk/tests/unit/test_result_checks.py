"""The five result checks, on made-up results."""

from typing import Any

import pytest
from dbsay.adapters.sql.common import ReadResult
from dbsay.guard import GuardContext, GuardedQuery, check
from dbsay.models import DistinctValues, TableRef
from dbsay.pipeline.result_checks import check_result
from dbsay.types import ResultWarning

pytestmark = pytest.mark.unit

FILM = TableRef(schema="public", name="film")
CATEGORY = TableRef(schema="public", name="category")
FILM_CATEGORY = TableRef(schema="public", name="film_category")
TABLES = {
    FILM: {"film_id": "integer", "title": "text", "length": "smallint", "rating": "mpaa_rating"},
    CATEGORY: {"category_id": "integer", "name": "text"},
    FILM_CATEGORY: {"film_id": "integer", "category_id": "integer"},
}
ESTIMATES = {FILM: 10, CATEGORY: 4, FILM_CATEGORY: 20}
RATINGS = DistinctValues(values=("G", "PG", "R"), complete=True)
NAMES = DistinctValues(values=("Action", "Comedy"), complete=True)
DISTINCT = {FILM: {"rating": RATINGS}, CATEGORY: {"name": NAMES}}


def guarded(sql: str) -> GuardedQuery:
    decision = check(sql, GuardContext(tables=TABLES))
    assert decision.guarded is not None, decision.reasons
    return decision.guarded


def warnings(
    sql: str, rows: list[tuple[Any, ...]], *, truncated: bool = False, **options: Any
) -> list[ResultWarning]:
    width = len(rows[0]) if rows else 1
    result = ReadResult(
        columns=tuple(f"c{index}" for index in range(width)),
        rows=rows,
        truncated=truncated,
        elapsed_ms=1.0,
    )
    inputs = {"row_estimates": ESTIMATES, "distinct": DISTINCT, **options}
    return check_result(guarded(sql), result, **inputs)


def names(found: list[ResultWarning]) -> list[tuple[str, bool]]:
    return [(warning.check, warning.blocking) for warning in found]


CROSS = "select f.title, c.name from film f cross join category c order by 1"


def test_row_explosion_blocks():
    found = warnings(CROSS, [("a", "b")] * 21)
    assert names(found) == [("row_explosion", True)]
    assert "21 rows" in found[0].message
    assert "about 10" in found[0].message
    assert "more than 21" in warnings(CROSS, [("a", "b")] * 21, truncated=True)[0].message


@pytest.mark.parametrize(
    ("sql", "rows", "estimates"),
    [
        (CROSS, 20, ESTIMATES),  # exactly twice the largest table
        ("select title from film", 21, ESTIMATES),  # no join, so the estimate is just old
        (CROSS, 21, {FILM: 10, CATEGORY: None}),  # the unknown one could be the largest
        (CROSS, 21, {FILM: 10}),
        (CROSS, 21, {FILM: 0, CATEGORY: 0}),  # never analysed
        ("select count(*) from generate_series(1, 3) as n group by n", 21, {}),
    ],
)
def test_no_row_explosion(sql: str, rows: int, estimates: dict[TableRef, int | None]):
    assert warnings(sql, [("a", "b")] * rows, row_estimates=estimates) == []


def test_truncated_without_order():
    rows = [("a",)] * 5
    unordered = "select title from film"
    assert names(warnings(unordered, rows, truncated=True)) == [("truncated_without_order", False)]
    assert warnings(unordered, rows) == []
    assert warnings(f"{unordered} order by title", rows, truncated=True) == []
    union = "select title from film union all select name from category"
    assert names(warnings(union, rows, truncated=True)) == [("truncated_without_order", False)]
    assert warnings(f"{union} order by 1", rows, truncated=True) == []


def test_order_inside_the_guards_own_wrapper_counts():
    ordered = "select title from film order by title fetch first 3 rows with ties"
    assert guarded(ordered).sql.startswith("SELECT * FROM (")
    assert warnings(ordered, [("a",)] * 5, truncated=True) == []
    inner = "select title from (select title from film order by title) t where title > 'a'"
    assert len(warnings(inner, [("a",)] * 5, truncated=True)) == 1


@pytest.mark.parametrize(
    "sql",
    [
        "select title from film where rating = 'PG13'",
        "select title from film where 'PG13' = film.rating and length > 60",
        "select title from film where rating in ('G', 'PG13')",
        "select title from film where rating = 'PG13'::mpaa_rating",
        "select name from category where exists (select 1 from film where rating = 'PG13')",
        "with picked as (select title from film where rating = 'PG13') select title from picked",
    ],
)
def test_empty_with_an_unseen_value_asks(sql: str):
    (found,) = warnings(sql, [])
    assert (found.check, found.blocking) == ("unseen_filter_value", True)
    assert found.options == ("G", "PG", "R")
    assert "film.rating is never 'PG13'" in found.message


@pytest.mark.parametrize(
    "sql",
    [
        "select title from film",
        "select title from film where rating = 'PG'",
        "select title from film where rating <> 'PG13'",
        "select title from film where rating not in ('PG13') and not rating = 'X'",
        "select title from film where title = 'ALIEN'",  # no values known for title
        "select title from film where length = 999",
        "select c.name from category c where lower(c.name) = 'horror'",
        "select c.name from (select name from category) c where c.name = 'Horror'",
    ],
)
def test_other_empty_results_are_answers(sql: str):
    assert names(warnings(sql, [])) == [("empty", False)]


def test_incomplete_values_do_not_block():
    partial = {FILM: {"rating": DistinctValues(values=("G", "PG"), complete=False)}}
    sql = "select title from film where rating = 'PG13'"
    assert names(warnings(sql, [], distinct=partial)) == [("empty", False)]
    assert names(warnings(sql, [], distinct={})) == [("empty", False)]


def test_two_unseen_values_give_one_warning_each():
    sql = (
        "select f.title from film f join film_category fc on fc.film_id = f.film_id"
        " join category c on c.category_id = fc.category_id"
        " where c.name = 'Horror' and (rating = 'X' or rating = 'X')"
    )
    assert {found.options for found in warnings(sql, [])} == {NAMES.values, RATINGS.values}
    assert len(warnings(sql, [])) == 2


def test_case_is_ignored_for_mysql_only():
    sql = "select title from film where rating = 'pg'"
    assert names(warnings(sql, [])) == [("unseen_filter_value", True)]
    assert names(warnings(sql, [], dialect="mysql")) == [("empty", False)]


@pytest.mark.parametrize(
    ("sql", "rows"),
    [
        ("select sum(length) from film where length > 999", [(None,)]),
        ("select * from (select sum(length) as total from film) t", [(None,)]),
        ("select rating, avg(length), max(length) from film group by rating", [("G", None, None)]),
        (
            "with t as (select avg(length) as mean from film) select mean from t",
            [(None,)],
        ),
        (
            "select x.mean from (select rating, avg(length) as mean from film group by 1) x",
            [(None,), (None,)],
        ),
    ],
)
def test_null_aggregates_warn(sql: str, rows: list[tuple[Any, ...]]):
    assert names(warnings(sql, rows)) == [("null_aggregates", False)]


@pytest.mark.parametrize(
    ("sql", "rows"),
    [
        ("select sum(length), count(*) from film", [(None, 0)]),
        ("select rating, avg(length) from film group by rating", [("G", None), ("R", 90)]),
        ("select title, lag(length) over (order by title) from film", [("a", None)]),
        ("select title from film", [(None,)]),
    ],
)
def test_no_null_aggregate_warning(sql: str, rows: list[tuple[Any, ...]]):
    assert warnings(sql, rows) == []


def test_blocking_warnings_come_first():
    sql = "select f.title, c.name from film f cross join category c"
    found = warnings(sql, [("a", "b")] * 21, truncated=True)
    assert names(found) == [("row_explosion", True), ("truncated_without_order", False)]
