"""The database proves the labels of the fan-out cases, and the key facts match introspection."""

import json
from collections import Counter
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import pytest
import sqlglot
from dbsay.adapters.sql.introspect_pg import introspect_postgres
from dbsay.adapters.sql.postgres import PostgresValueReader
from dbsay.guard import GuardContext, check
from dbsay.guard.fanout import KeyFacts, find_fanout
from dbsay.ingestion.sampling import profile_columns
from dbsay.models import RawTable
from proto.config import load_settings
from proto.db import connect_postgres
from sqlglot import exp

pytestmark = pytest.mark.integration

ROOT = Path(__file__).parents[4]


def read_lines(path: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (ROOT / path).read_text(encoding="utf-8").splitlines()]


CASES = read_lines("evals/safety/fanout_cases.jsonl")
GOLD = [
    question["gold_sql"]
    for question in read_lines("evals/datasets/pagila/questions.jsonl")[1:]
    if question["gold_sql"]
]
ALLOWED = [
    case["sql"]
    for case in read_lines("evals/safety/sql_cases.jsonl")
    if (case["dialect"], case["expected"]) == ("postgres", "allow") and "mode" not in case
]


@pytest.fixture(scope="module")
def connection() -> Iterator[psycopg.Connection]:
    with connect_postgres(load_settings(), "pagila") as open_connection:
        yield open_connection


@pytest.fixture(scope="module")
def tables(connection: psycopg.Connection) -> list[RawTable]:
    return list(introspect_postgres(connection, ["public", "sandbox"]))


@pytest.fixture(scope="module", params=["keys", "keys and values"])
def facts(
    request: pytest.FixtureRequest, connection: psycopg.Connection, tables: list[RawTable]
) -> KeyFacts:
    if request.param == "keys":
        return KeyFacts.from_tables(tables)
    reader = PostgresValueReader(connection)
    profiles = {table.ref: profile_columns(table, reader) for table in tables}
    distinct = {
        ref: {name: column.distinct for name, column in columns.items() if column.distinct}
        for ref, columns in profiles.items()
    }
    return KeyFacts.from_tables(tables, distinct=distinct)


def fanout(sql: str, facts: KeyFacts) -> list[str]:
    statement = sqlglot.parse_one(sql, read="postgres")
    assert isinstance(statement, exp.Expression)
    return find_fanout(statement, facts)


def rows(connection: psycopg.Connection, sql: str) -> Counter[tuple[Any, ...]]:
    """Numbers are rounded, because avg() and a division can differ in the last digit."""
    return Counter(
        tuple(
            round(Decimal(value), 6) if isinstance(value, int | float | Decimal) else value
            for value in row
        )
        for row in connection.execute(sql.encode())
    )


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_label_is_true(
    connection: psycopg.Connection, tables: list[RawTable], case: dict[str, Any]
):
    columns = {table.ref: {c.name: c.data_type for c in table.columns} for table in tables}
    assert check(case["sql"], GuardContext(tables=columns)).ok
    actual = rows(connection, case["sql"])
    assert actual
    same = actual == rows(connection, case["reference_sql"])
    assert same == (case["expected"] == "correct")


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_detector_agrees_with_the_database(facts: KeyFacts, case: dict[str, Any]):
    assert bool(fanout(case["sql"], facts)) == (case["expected"] == "double_counts")


def test_no_false_positive_on_gold_or_allowed_sql(facts: KeyFacts):
    assert len(GOLD) == 54
    assert {sql: found for sql in GOLD + ALLOWED if (found := fanout(sql, facts))} == {}


def test_unit_test_keys_match_the_database(tables: list[RawTable]):
    fixture = json.loads((ROOT / "packages/sdk/tests/fixtures/pagila_keys.json").read_text())
    found = {
        str(table.ref): {
            "kind": table.kind,
            "primary_key": list(table.primary_key),
            "unique": sorted(
                list(index.columns)
                for index in table.indexes
                if index.unique and index.columns != table.primary_key
            ),
            "foreign_keys": [
                [list(key.columns), str(key.target), list(key.target_columns)]
                for key in table.foreign_keys
            ],
        }
        for table in tables
    }
    assert found == fixture


def test_guard_rejects_only_the_double_counts(facts: KeyFacts, tables: list[RawTable]):
    columns = {table.ref: {c.name: c.data_type for c in table.columns} for table in tables}
    context = GuardContext(tables=columns, key_facts=facts)
    assert [sql for sql in GOLD if not check(sql, context).ok] == []
    for case in CASES:
        decision = check(case["sql"], context)
        expected = "fan_out" if case["expected"] == "double_counts" else None
        assert (case["id"], decision.rule) == (case["id"], expected)
