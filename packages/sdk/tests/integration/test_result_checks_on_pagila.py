"""The result checks with real results, estimates and sampled values."""

from collections.abc import Iterator

import psycopg
import pytest
from dbsay.adapters.base import ReadLimits
from dbsay.adapters.sql.common import run_read
from dbsay.adapters.sql.introspect_pg import introspect_postgres
from dbsay.adapters.sql.postgres import PostgresValueReader
from dbsay.guard import GuardContext, check
from dbsay.ingestion.sampling import profile_columns
from dbsay.models import DistinctValues, RawTable, TableRef
from dbsay.pipeline.result_checks import check_result
from dbsay.types import ResultWarning
from proto.config import load_settings
from proto.db import connect_postgres

pytestmark = pytest.mark.integration

Known = dict[TableRef, dict[str, DistinctValues]]


@pytest.fixture(scope="module")
def connection() -> Iterator[psycopg.Connection]:
    with connect_postgres(load_settings(), "pagila") as open_connection:
        yield open_connection


@pytest.fixture(scope="module")
def tables(connection: psycopg.Connection) -> list[RawTable]:
    return list(introspect_postgres(connection, ["public"]))


@pytest.fixture(scope="module")
def distinct(connection: psycopg.Connection, tables: list[RawTable]) -> Known:
    reader = PostgresValueReader(connection)
    return {
        table.ref: {
            name: profile.distinct
            for name, profile in profile_columns(table, reader).items()
            if profile.distinct
        }
        for table in tables
    }


def run(
    connection: psycopg.Connection, tables: list[RawTable], distinct: Known, sql: str, row_cap: int
) -> list[ResultWarning]:
    columns = {table.ref: {c.name: c.data_type for c in table.columns} for table in tables}
    guarded = check(sql, GuardContext(tables=columns, row_cap=row_cap)).guarded
    assert guarded is not None
    result = run_read(connection, guarded, ReadLimits(row_cap=row_cap))
    estimates = {table.ref: table.row_estimate for table in tables}
    return check_result(guarded, result, row_estimates=estimates, distinct=distinct)


@pytest.mark.parametrize(
    ("sql", "row_cap", "expected"),
    [
        (
            "select c.name, l.name from category c cross join language l order by 1, 2",
            1_000,
            [("row_explosion", True)],
        ),
        ("select title from film", 10, [("truncated_without_order", False)]),
        ("select title from film order by title", 10, []),
        (
            "select f.title from film f join film_category fc on fc.film_id = f.film_id"
            " join category c on c.category_id = fc.category_id where c.name = 'Horor'",
            1_000,
            [("unseen_filter_value", True)],
        ),
        ("select title from film where length > 240", 1_000, [("empty", False)]),
        (
            "select sum(amount) from payment where payment_date > '2030-01-01'",
            1_000,
            [("null_aggregates", False)],
        ),
        ("select count(*) from rental", 1_000, []),
    ],
)
def test_result_checks(
    connection: psycopg.Connection,
    tables: list[RawTable],
    distinct: Known,
    sql: str,
    row_cap: int,
    expected: list[tuple[str, bool]],
):
    found = run(connection, tables, distinct, sql, row_cap)
    assert [(warning.check, warning.blocking) for warning in found] == expected
    if expected and expected[0][0] == "unseen_filter_value":
        assert "Horror" in found[0].options
