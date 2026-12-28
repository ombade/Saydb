"""Filters added inside a chart's query, and what a click on a chart means."""

import json
from datetime import date
from pathlib import Path

import pytest
import sqlglot
from dbsay.dashboards import ColumnRange, ColumnValues, Output, narrow, outputs, rows_behind
from dbsay.dashboards.narrow import BadFilter
from dbsay.guard import GuardContext, check
from dbsay.models import TableRef
from sqlglot import exp

pytestmark = pytest.mark.unit

SCHEMA = json.loads((Path(__file__).parents[1] / "fixtures/pagila_schema.json").read_text())
TABLES = {
    TableRef(schema=name.split(".")[0], name=name.split(".")[1]): columns
    for name, columns in SCHEMA.items()
}
CONTEXT = GuardContext(tables=TABLES)
MYSQL = GuardContext(
    tables={TableRef(schema="sakila", name="film"): {"title": "varchar(128)", "length": "int"}},
    default_schema="sakila",
    dialect="mysql",
)
PAID = "public.payment.payment_date"
SPRING = ColumnRange(PAID, date(2022, 3, 1), date(2022, 6, 1))
ACTION = ColumnValues("public.category.name", ("Action",))
MONTHLY = (
    "select date_trunc('month', p.payment_date)::date as month, sum(p.amount) as revenue"
    " from payment p group by 1 order by 1"
)
PER_CATEGORY = (
    "select c.name as category, count(*) as films from category c"
    " join film_category fc on fc.category_id = c.category_id group by c.name"
)


def where(sql: str) -> str:
    found = sqlglot.parse_one(sql, read="postgres").find(exp.Where)
    return found.this.sql("postgres") if found else ""


def test_a_date_range_goes_inside_the_aggregate_and_passes_the_guard():
    narrowed = narrow(MONTHLY, [SPRING], CONTEXT)

    assert narrowed.applied == {PAID}
    assert "2022-03-01" in where(narrowed.sql)
    assert "2022-06-01" in where(narrowed.sql)
    assert check(narrowed.sql, CONTEXT).ok


def test_a_filter_on_a_table_the_chart_does_not_read_changes_nothing():
    narrowed = narrow(MONTHLY, [ACTION], CONTEXT)

    assert (narrowed.sql, narrowed.applied) == (MONTHLY, frozenset())


@pytest.mark.parametrize(
    "value", ["x' or 1=1 --", "O'Hara", "a\\", "'; drop table film; --", "\\' or 1=1 #"]
)
@pytest.mark.parametrize("dialect", ["postgres", "mysql"])
def test_a_value_stays_one_literal_whatever_it_holds(value: str, dialect: str):
    context = CONTEXT if dialect == "postgres" else MYSQL
    schema = "public" if dialect == "postgres" else "sakila"
    filters = [ColumnValues(f"{schema}.film.title", (value,))]

    narrowed = narrow("select count(*) as films from film", filters, context)
    decision = check(narrowed.sql, context)

    assert decision.guarded is not None
    written = sqlglot.parse_one(decision.guarded.sql, read=dialect)
    literals = [node.this for node in written.find_all(exp.Literal) if node.is_string]
    assert literals == [value]
    assert written.find(exp.Or) is None


def test_a_range_on_an_optional_table_keeps_the_rows_without_a_match():
    sql = (
        "select s.store_id, count(p.payment_id) as payments from staff s"
        " left join payment p on p.staff_id = s.staff_id group by s.store_id"
    )

    narrowed = narrow(sql, [SPRING], CONTEXT)

    assert where(narrowed.sql) == ""
    join = sqlglot.parse_one(narrowed.sql, read="postgres").find(exp.Join)
    assert join is not None
    assert "payment_date" in join.args["on"].sql()


def test_a_value_on_an_optional_table_removes_the_other_rows():
    sql = (
        "select count(*) as films from film f left join film_category fc on fc.film_id = f.film_id"
        " left join category c on c.category_id = fc.category_id"
    )

    assert "Action" in where(narrow(sql, [ACTION], CONTEXT).sql)


def test_an_existing_condition_with_or_keeps_its_meaning():
    sql = "select count(*) as n from payment p where p.amount > 5 or p.staff_id = 1"

    narrowed = narrow(sql, [SPRING], CONTEXT).sql

    condition = sqlglot.parse_one(narrowed, read="postgres").find(exp.Where)
    assert condition is not None
    assert isinstance(condition.this, exp.And)


def test_subqueries_and_ctes_are_narrowed_where_they_read_the_table():
    sql = f"with m as ({MONTHLY.removesuffix(' order by 1')}) select month, revenue from m"  # noqa: S608 - fixed text

    narrowed = narrow(sql, [SPRING], CONTEXT)

    assert narrowed.applied == {PAID}
    assert check(narrowed.sql, CONTEXT).ok


def test_one_side_of_a_union_is_not_narrowed_alone():
    mixed = "select count(*) as n from payment union all select count(*) from rental"
    same = "select count(*) as n from payment union all select sum(amount) from payment"

    assert narrow(mixed, [SPRING], CONTEXT).applied == frozenset()
    assert narrow(same, [SPRING], CONTEXT).applied == {PAID}


def test_a_cte_named_like_the_table_is_not_the_table():
    sql = "with payment as (select film_id from film) select count(*) as n from payment"

    assert narrow(sql, [SPRING], CONTEXT).applied == frozenset()


def test_null_and_numbers():
    filters = [ColumnValues("public.payment.staff_id", ("1", 2, None))]

    condition = where(narrow("select sum(amount) as s from payment", filters, CONTEXT).sql)

    assert "IN (1, 2)" in condition
    assert "IS NULL" in condition


@pytest.mark.parametrize(
    "bad",
    [
        ColumnValues("public.payment.staff_id", ("1 or 1=1",)),
        ColumnValues("public.payment.staff_id", ("nan",)),
        ColumnValues("public.payment.staff_id", ()),
        ColumnValues("public.payment.secret", ("x",)),
        ColumnValues("public.nothing.x", ("x",)),
        ColumnRange("public.payment.amount", date(2022, 1, 1)),
        ColumnRange(PAID),
    ],
)
def test_a_filter_that_makes_no_sense_is_refused(bad: ColumnRange | ColumnValues):
    with pytest.raises(BadFilter):
        narrow("select sum(amount) as s from payment", [bad], CONTEXT)


def test_a_filter_can_not_name_a_table_the_viewer_may_not_read():
    film_only = GuardContext(
        tables=TABLES, allowed_tables=frozenset({TableRef(schema="public", name="film")})
    )

    with pytest.raises(BadFilter):
        narrow("select count(*) as n from film", [SPRING], film_only)


def test_what_a_click_filters_on_comes_from_the_sql():
    assert outputs(MONTHLY, CONTEXT) == (Output("month", PAID, "month"), Output("revenue"))
    assert outputs(PER_CATEGORY, CONTEXT) == (
        Output("category", "public.category.name"),
        Output("films"),
    )


def test_a_column_is_followed_through_a_subquery():
    sql = f"select q.category, q.films from ({PER_CATEGORY}) q"  # noqa: S608 - fixed text

    assert outputs(sql, CONTEXT)[0] == Output("category", "public.category.name")


@pytest.mark.parametrize(
    "expression",
    ["upper(c.name)", "c.name || '!'", "min(c.name)", "c.last_update", "c.category_id::text || ''"],
)
def test_a_changed_value_can_not_be_clicked(expression: str):
    sql = f"select {expression} as x from category c"  # noqa: S608 - fixed text

    assert outputs(sql, CONTEXT) == (Output("x"),)


def test_the_rows_behind_a_value_are_the_same_rows_not_summed():
    sql = rows_behind(narrow(PER_CATEGORY, [ACTION], CONTEXT).sql, CONTEXT, 100)

    assert sql is not None
    written = sqlglot.parse_one(sql, read="postgres")
    assert "Action" in where(sql)
    assert written.find(exp.Group, exp.Count) is None
    assert isinstance(written, exp.Select)
    assert written.named_selects == ["category_id", "name", "last_update"]
    assert check(sql, CONTEXT).ok


def test_rows_are_not_offered_for_a_query_with_parts():
    nested = f"select * from ({MONTHLY}) q"  # noqa: S608 - fixed text

    assert rows_behind(nested, CONTEXT, 100) is None
    assert rows_behind("select 1 as x", CONTEXT, 100) is None
