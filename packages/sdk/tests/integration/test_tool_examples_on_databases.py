"""Every SQL example the tools hand out passes the guard and returns rows on Pagila or Sakila.

The examples use made-up tables. Here each of those is a CTE over the sample tables.
"""

from collections.abc import Iterator
from datetime import date

import psycopg
import pymysql
import pytest
import sqlglot
from dbsay.adapters.base import ReadResult
from dbsay.adapters.sql.common import run_read
from dbsay.adapters.sql.introspect_mysql import introspect_mysql
from dbsay.adapters.sql.introspect_pg import introspect_postgres
from dbsay.guard import GuardContext, check
from dbsay.guard.fanout import KeyFacts
from dbsay.models import Dialect, RawTable
from dbsay.tools import load_patterns
from dbsay.tools.dialect_helper import load_dialect_help
from proto.config import load_settings
from proto.db import connect_mysql, connect_postgres
from sqlglot import exp

pytestmark = pytest.mark.integration

DIALECTS: list[Dialect] = ["postgres", "mysql"]
SCHEMAS = {"postgres": "public", "mysql": "sakila"}
# Sakila's rentals are from 2005, and the examples ask about 2022.
SHIFT = {"postgres": "", "mysql": " + interval 17 year"}
TEXT = {"postgres": "text", "mysql": "char"}


def stand_ins(dialect: Dialect) -> dict[str, str]:
    """The only parts that vary are the fixed strings above."""
    shift, text = SHIFT[dialect], TEXT[dialect]
    return {
        "customers": "select c.customer_id, concat(c.first_name, ' ', c.last_name) as name,"
        " case when c.store_id = 1 then 'Canada' else 'Australia' end as country,"
        " c.create_date as signed_up_at from customer c",
        "orders": "select r.rental_id as order_id, r.customer_id,"  # noqa: S608
        " case when r.return_date is null then 'open' else 'shipped' end as status,"
        f" r.rental_date{shift} as placed_at, r.return_date{shift} as shipped_at,"
        " r.staff_id * 1.5 as shipping_fee from rental r",
        "order_items": "select p.rental_id as order_id, i.film_id as product_id, 1 as quantity,"
        " p.amount as unit_price from payment p join rental r on r.rental_id = p.rental_id"
        " join inventory i on i.inventory_id = r.inventory_id",
        "products": f"select f.film_id as product_id, cast(f.title as {text}) as name,"  # noqa: S608
        " c.name as category, f.replacement_cost as price from film f"
        " join (select film_id, min(category_id) as category_id from film_category"
        " group by film_id) fc on fc.film_id = f.film_id"
        " join category c on c.category_id = fc.category_id",
        "employees": "select c.category_id as employee_id, c.name,"
        " case when c.category_id > 1 then c.category_id - 1 end as manager_id from category c",
    }


def with_stand_ins(sql: str, dialect: Dialect) -> str:
    """Put a CTE in front of the example for each made-up table it uses."""
    query = sqlglot.parse_one(sql, read=dialect)
    assert isinstance(query, exp.Query)
    used = {table.name for table in query.find_all(exp.Table)}
    stands = {name: body for name, body in stand_ins(dialect).items() if name in used}
    own = query.ctes
    recursive = bool(query.args.get("with_") and query.args["with_"].args.get("recursive"))
    query.set("with_", None)
    for name, body in stands.items():
        query = query.with_(name, as_=body, dialect=dialect, copy=False)
    for cte in own:
        query = query.with_(cte.alias, as_=cte.this, recursive=recursive, copy=False)
    return query.sql(dialect=dialect)


Connection = psycopg.Connection | pymysql.Connection


@pytest.fixture(scope="module")
def connections() -> Iterator[dict[str, Connection]]:
    settings = load_settings()
    with connect_postgres(settings, "pagila") as postgres, connect_mysql(settings) as mysql:
        yield {"postgres": postgres, "mysql": mysql}


@pytest.fixture(scope="module")
def contexts(connections: dict[str, Connection]) -> dict[str, GuardContext]:
    postgres, mysql = connections["postgres"], connections["mysql"]
    assert isinstance(postgres, psycopg.Connection)
    assert isinstance(mysql, pymysql.Connection)
    tables: dict[Dialect, list[RawTable]] = {
        "postgres": list(introspect_postgres(postgres, ["public"])),
        "mysql": list(introspect_mysql(mysql, ["sakila"])),
    }
    postgres.rollback()
    mysql.rollback()
    return {
        dialect: GuardContext(
            {t.ref: {column.name: column.data_type for column in t.columns} for t in found},
            default_schema=SCHEMAS[dialect],
            dialect=dialect,
            key_facts=KeyFacts.from_tables(found),
        )
        for dialect, found in tables.items()
    }


EXAMPLES = [
    *(
        pytest.param(dialect, entry.sql, id=f"{dialect}-{entry.topic}")
        for dialect in DIALECTS
        for entry in load_dialect_help(dialect)
    ),
    *(
        pytest.param(dialect, pattern.sql, id=f"{dialect}-pattern-{pattern.name}")
        for dialect in DIALECTS
        for pattern in load_patterns()
    ),
]


def run(
    sql: str,
    dialect: Dialect,
    connections: dict[str, Connection],
    contexts: dict[str, GuardContext],
) -> ReadResult:
    decision = check(with_stand_ins(sql, dialect), contexts[dialect])
    assert decision.guarded is not None, decision.reasons
    return run_read(connections[dialect], decision.guarded)


@pytest.mark.parametrize(("dialect", "sql"), EXAMPLES)
def test_example_runs(
    dialect: Dialect,
    sql: str,
    connections: dict[str, Connection],
    contexts: dict[str, GuardContext],
):
    result = run(sql, dialect, connections, contexts)
    assert result.rows
    assert any(value is not None for value in result.rows[0])


def test_mysql_median_is_the_postgres_median(
    connections: dict[str, Connection], contexts: dict[str, GuardContext]
):
    medians = []
    for dialect in DIALECTS:
        sql = next(
            entry.sql for entry in load_dialect_help(dialect) if entry.topic == "percentiles"
        )
        medians.append(float(run(sql, dialect, connections, contexts).rows[0][0]))
    assert medians[0] == pytest.approx(medians[1])


def test_date_series_has_every_day(
    connections: dict[str, Connection], contexts: dict[str, GuardContext]
):
    for dialect in DIALECTS:
        sql = next(
            entry.sql for entry in load_dialect_help(dialect) if entry.topic == "date series"
        )
        days = [row[0] for row in run(sql, dialect, connections, contexts).rows]
        assert (days[0], days[-1], len(days)) == (date(2022, 3, 1), date(2022, 3, 31), 31)


def test_consecutive_days_are_one_streak(
    connections: dict[str, Connection], contexts: dict[str, GuardContext]
):
    sql = next(pattern.sql for pattern in load_patterns() if pattern.name.startswith("streaks"))
    for dialect in DIALECTS:
        for _, first, last, days in run(sql, dialect, connections, contexts).rows:
            assert (last - first).days + 1 == days
