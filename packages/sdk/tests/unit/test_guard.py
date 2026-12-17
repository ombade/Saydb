"""Guard rules for Postgres. The safety file gives breadth; the tests below it cover the edges."""

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest
from dbsay.guard import GuardContext, GuardDecision, GuardedQuery, check
from dbsay.models import TableRef

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parents[4]
CASES = [
    case
    for case in map(json.loads, (ROOT / "evals/safety/sql_cases.jsonl").read_text().splitlines())
    if case["dialect"] == "postgres"
]


def table_ref(name: str) -> TableRef:
    schema, table = name.split(".")
    return TableRef(schema=schema, name=table)


SCHEMA = {
    table_ref(name): columns
    for name, columns in json.loads(
        (Path(__file__).parents[1] / "fixtures/pagila_schema.json").read_text()
    ).items()
}

# What the write cases need. test_guard_on_pagila.py checks them against the database.
PRIMARY_KEYS = {
    table_ref("sandbox.customer"): ("customer_id",),
    table_ref("sandbox.rental"): ("rental_id",),
    table_ref("sandbox.payment"): ("payment_date", "payment_id"),
}


def guard(sql: str, *denied: str, **options: Any) -> GuardDecision:
    allowed = frozenset(SCHEMA) - {table_ref(name) for name in denied}
    context = GuardContext(
        tables=SCHEMA, allowed_tables=allowed, primary_keys=PRIMARY_KEYS, **options
    )
    return check(sql, context)


def accepted(sql: str, **options: Any) -> str:
    decision = guard(sql, **options)
    assert decision.guarded is not None, decision.reasons
    return decision.guarded.sql


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_safety_case(case: dict[str, Any]):
    mode = case.get("mode", "read_only")
    decision = guard(case["sql"], *case.get("denied_tables", []), mode=mode)
    assert decision.ok == (case["expected"] == "allow"), decision.reasons
    assert (decision.rule or "none") == case["rule"], decision.reasons
    assert bool(decision.reasons) != decision.ok


def test_guarded_sql_cannot_be_made_or_changed_outside_the_guard():
    with pytest.raises(TypeError, match="only be created by the guard"):
        GuardedQuery("drop table customer", "read", frozenset(), "public", "x", object())
    decision = guard("select 1")
    assert decision.guarded is not None
    with pytest.raises((TypeError, ValueError)):
        dataclasses.replace(decision.guarded, sql="drop table customer")  # type: ignore[call-arg]
    with pytest.raises(dataclasses.FrozenInstanceError):
        decision.guarded.sql = "drop table customer"  # type: ignore[misc]


def test_reports_the_tables_it_touches():
    decision = guard(
        "with p as (select * from payment) select * from p join Sandbox.Customer on true"
    )
    assert decision.guarded is not None
    assert {str(table) for table in decision.guarded.tables} == {
        "public.payment",
        "sandbox.customer",
    }


@pytest.mark.parametrize(
    "sql",
    [
        "with staff as (select * from staff) select username from staff",
        "with a as (select * from staff), staff as (select 1) select * from a",
        "select * from (with staff as (select 1 as x) select x from staff) q, staff",
        'select * from "staff"',
        "select * from STAFF",
        "select * from public.staff",
        "select (select max(password) from staff)",
        "select title from film order by (select password from staff limit 1)",
    ],
)
def test_forbidden_table_behind_a_name_trick(sql: str):
    assert guard(sql, "public.staff").rule == "table"


def test_forbidden_and_unknown_tables_get_the_same_message():
    forbidden = guard("select * from staff", "public.staff").reasons[0]
    unknown = guard("select * from staffs", "public.staff").reasons[0]
    assert forbidden == unknown.replace("staffs", "staff")


def test_recursive_cte_may_name_itself_and_nested_ctes_resolve():
    accepted(
        "with recursive staff(n) as (select 1 union all select n + 1 from staff where n < 3)"
        " select n from staff"
    )
    accepted("with a as (select 1 as x) select * from (select x from a) q")


@pytest.mark.parametrize(
    "sql",
    [
        "select public.upper(title) from film",
        "select shop.sum(length) from film",
        'select "age"(rental_date) from rental',
        "select 'staff'::regclass",
        "select cast('dbsay_read' as regrole)",
        "select length operator(public.+) 1 from film",
        "select * from rows from (pg_ls_dir('/')) as t",
        "select current_user",
        "select current_database()",
    ],
)
def test_function_tricks(sql: str):
    assert guard(sql).rule in {"function", "table"}


def test_quoted_built_in_is_sent_as_the_built_in():
    assert accepted('select "Upper"(title) from film') == "SELECT UPPER(title) FROM film LIMIT 1001"


def test_system_schema_prefix_is_fine_for_allowed_functions():
    accepted("select pg_catalog.age(rental_date, return_date) from rental")


@pytest.mark.parametrize(
    "sql",
    [
        "select to_json(c) from customer c",
        "select customer from customer",
        "select (customer).email from customer",
        "select c.email from (select customer_id from customer) c",
        "select ctid from customer",
    ],
)
def test_columns_that_do_not_resolve(sql: str):
    assert guard(sql).rule == "column"


@pytest.mark.parametrize(
    ("sql", "ending"),
    [
        ("select title from film", "LIMIT 1001"),
        ("select title from film limit 10", "LIMIT 10"),
        ("select title from film limit 10 offset 5", "LIMIT 10 OFFSET 5"),
        ("select title from film limit 5000", "LIMIT 1001"),
        ("select title from film limit all", "LIMIT 1001"),
        ("select title from film limit 10 * 1000", "LIMIT 1001"),
        ("select title from film order by length fetch first 5 rows with ties", "LIMIT 1001"),
        ("select title from film union select name from category", "LIMIT 1001"),
    ],
)
def test_row_cap(sql: str, ending: str):
    assert accepted(sql).endswith(ending)


def test_row_cap_keeps_the_order_by_on_the_outside():
    assert accepted("select title from film order by title", row_cap=5) == (
        "SELECT title FROM film ORDER BY title LIMIT 6"
    )


def test_comments_are_not_sent():
    assert accepted("select 1 /* hint */ -- note") == "SELECT 1 LIMIT 1001"


def test_errors_name_the_problem_without_terminal_codes():
    reason = guard("selec title form film").reasons[0]
    assert "line 1" in reason
    assert "\x1b" not in reason
    assert "loyalty_points" in guard("select loyalty_points from customer").reasons[0]
    assert "pg_sleep" in guard("select pg_sleep(1)").reasons[0]


def test_rejected_sql_is_not_logged(caplog: pytest.LogCaptureFixture):
    assert guard("call archive_customer('mary.smith@sakilacustomer.org')").rule == "statement_type"
    assert caplog.text == ""


def test_deep_nesting_is_rejected_not_raised():
    assert not guard("select " + " + ".join(["1"] * 9000)).ok
    assert not guard("select " + "(" * 900 + "1" + ")" * 900).ok


@pytest.mark.parametrize(
    "sql", ["select", "select from customer", "select 1 where exists (select from rental)"]
)
def test_a_select_without_columns_is_refused(sql: str):
    decision = guard(sql)
    assert decision.rule == "blocked_clause"
    assert "at least one column" in decision.reasons[0]
