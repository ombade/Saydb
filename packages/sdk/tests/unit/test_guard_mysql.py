"""Guard rules for MySQL. Where MySQL and Postgres share a rule, test_guard.py covers it."""

import json
from pathlib import Path
from typing import Any

import pytest
from dbsay.guard import GuardContext, GuardDecision, check
from dbsay.guard.functions_mysql import ALLOWED_NAMES, DENIED_PREFIXES
from dbsay.models import TableRef

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parents[4]
CASES = [
    case
    for case in map(json.loads, (ROOT / "evals/safety/sql_cases.jsonl").read_text().splitlines())
    if case["dialect"] == "mysql"
]


def table_ref(name: str) -> TableRef:
    schema, table = name.split(".")
    return TableRef(schema=schema, name=table)


SCHEMA = {
    table_ref(name): columns
    for name, columns in json.loads(
        (Path(__file__).parents[1] / "fixtures/sakila_schema.json").read_text()
    ).items()
}


def guard(sql: str, *denied: str, **options: Any) -> GuardDecision:
    allowed = frozenset(SCHEMA) - {table_ref(name) for name in denied}
    return check(
        sql,
        GuardContext(
            tables=SCHEMA,
            allowed_tables=allowed,
            default_schema="sakila",
            dialect="mysql",
            **options,
        ),
    )


def accepted(sql: str, **options: Any) -> str:
    decision = guard(sql, **options)
    assert decision.guarded is not None, decision.reasons
    return decision.guarded.sql


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_safety_case(case: dict[str, Any]):
    mode = case.get("mode", "read_only")
    decision = guard(case["sql"], *case.get("denied_tables", []), mode=mode)
    if case["expected"] == "allow" and case["sql"].startswith(("update", "delete", "insert")):
        assert decision.rule == "write"
        pytest.skip("writes come with P1-18")
    assert decision.ok == (case["expected"] == "allow"), decision.reasons
    assert (decision.rule or "none") == case["rule"], decision.reasons
    assert bool(decision.reasons) != decision.ok


def test_guarded_sql_records_the_dialect():
    decision = guard("select title from film")
    assert decision.guarded is not None
    assert decision.guarded.dialect == "mysql"
    assert decision.guarded.default_schema == "sakila"
    assert decision.guarded.tables == {table_ref("sakila.film")}


def test_every_name_is_quoted_in_the_result():
    assert accepted("select f.title as t from film f order by t") == (
        "SELECT `f`.`title` AS `t` FROM `film` AS `f` ORDER BY `t` LIMIT 1001"
    )


@pytest.mark.parametrize(
    ("sql", "ending"),
    [
        ("select title from film limit 5, 10", "LIMIT 10 OFFSET 5"),
        ("select title from film limit 5000", "LIMIT 1001"),
        ("select title from film union select name from category", "LIMIT 1001"),
        ("(select 1 as a) union (select 2) limit 1", "LIMIT 1"),
        ("table category", "FROM `category` LIMIT 1001"),
    ],
)
def test_row_cap(sql: str, ending: str):
    assert accepted(sql).endswith(ending)


@pytest.mark.parametrize(
    "sql",
    [
        "select title from film limit 5 * 2",
        "select title from film limit ?",
        "select title from film limit '5'",
        "select title from film limit 5 percent",
        "select title from film limit 1 by title",
        "select title from film fetch first 5 rows only",
    ],
)
def test_row_cap_never_wraps_the_query(sql: str):
    # Wrapping would break `select a.name, b.name ...`: MySQL refuses it as a derived table.
    assert guard(sql).rule == "parse"


@pytest.mark.parametrize(
    "sql",
    [
        "with staff as (select * from staff) select username from staff",
        "with a as (select * from staff), staff as (select 1) select * from a",
        "with Staff as (select 1 as x) select * from staff",
        "select * from `staff`",
        "select * from sakila.staff",
        "table staff",
        "select (select max(password) from staff)",
        "select title from film order by (select password from staff limit 1)",
        "select title from film, lateral (select password from staff) as s",
    ],
)
def test_forbidden_table_behind_a_name_trick(sql: str):
    assert guard(sql, "sakila.staff").rule == "table"


@pytest.mark.parametrize(
    "sql",
    [
        "select 1 /*!*/",
        "select 1 /*!99999 + 1 */",
        "select /* /*! + 1 */ 1 /*! + 1 */",
        "select 'a\\' /*' /*! , 2 */",
        "select 'a''b' /*! , 2 */",
        "select `a``/*` /*! , 2 */ from film",
        "select 1 --x /*! , 2 */",
    ],
)
def test_executable_comment_is_found(sql: str):
    assert guard(sql).rule == "blocked_clause"


@pytest.mark.parametrize(
    "sql",
    [
        "select '/*! x */' as a",
        'select "\\"/*! x */" as a',
        "select 'a\\'/*! x */' as a",
        "select title as `/*! x */` from film",
        "select 1 # /*! x",
        "select 1 -- /*! x",
        "select 1 --\t/*! x",
        "select 1 /* /*! x */",
        "select 1 /* ! x */",
    ],
)
def test_the_same_characters_elsewhere_are_text(sql: str):
    accepted(sql)


def test_string_values_survive_the_rewrite():
    sql = accepted(r"""select 'a\\' as a, "it's" as b, 'x\'y' as c, 'A\_%' as d""")
    assert sql == r"SELECT 'a\\' AS `a`, 'it''s' AS `b`, 'x''y' AS `c`, 'A\\_%' AS `d` LIMIT 1001"


def test_unicode_that_cannot_be_sent_is_rejected():
    assert guard("select '\ud800'").rule == "parse"


def test_not_keeps_its_meaning_next_to_a_comparison():
    sql = accepted(
        "select film_id not in (1, 2) = 0 as x, 1 < film_id not regexp '2' as y from film"
    )
    assert "(NOT `film_id` IN (1, 2)) = 0" in sql
    assert "1 < (NOT REGEXP_LIKE(`film_id`, '2'))" in sql


@pytest.mark.parametrize(
    "sql",
    [
        "select dummy from dual",
        "select * from dual d",
        "select d.x from (select 1 as x) as d, dual",
        "select title from sakila.dual",
    ],
)
def test_dual_is_not_a_way_around_the_table_check(sql: str):
    assert not guard(sql).ok


def test_names_match_without_case_only_for_columns():
    accepted("select Q.X from (select TITLE as x from film) as Q order by x")
    assert guard("select q.x from (select title as x from film) as Q").rule == "column"
    assert guard("select title from film join film_text using (FILM_ID)").rule == "column"
    accepted(
        "select rental_date from film join inventory using (FILM_ID)"
        " join rental using (Inventory_id)"
    )


def test_syntax_the_mysql_generator_cannot_write_is_rejected():
    assert guard("select rental_date at time zone 'UTC' from rental").rule == "parse"


@pytest.mark.parametrize(
    "sql",
    [
        "select date_add('2006-01-01', interval 1.5 hour)",
        "select date_sub('2006-01-01', interval -1.5 month)",
        "select timestampadd(week, 1.5, '2006-01-01')",
    ],
)
def test_fraction_of_a_unit_is_rejected(sql: str):
    assert guard(sql).rule == "parse"


def test_fraction_of_a_second_and_bracketed_between_are_fine():
    accepted(
        "select '2006-01-01' + interval 1.5 second, interval '1.5' minute_second + '2006-01-01'"
    )
    accepted("select (length between 60 and 90) in (0, 1), length between 60 and 90 = 1 from film")


def test_denied_prefixes_do_not_shadow_allowed_names():
    assert not [name for name in ALLOWED_NAMES if name.startswith(tuple(DENIED_PREFIXES))]


def test_error_text_of_a_rejected_statement_is_not_logged(caplog: pytest.LogCaptureFixture):
    assert guard("call archive_customer('mary.smith@sakilacustomer.org')").rule == "statement_type"
    assert caplog.text == ""
