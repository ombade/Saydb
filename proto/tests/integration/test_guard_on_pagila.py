"""The guard sends rewritten SQL, so the rewrite has to mean the same as the original."""

import json
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from proto.config import load_settings
from proto.db import connect_postgres, load_columns
from proto.guard import GuardContext, TableRef, check

pytestmark = pytest.mark.integration

ROOT = Path(__file__).parents[3]


def read_lines(path: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (ROOT / path).read_text(encoding="utf-8").splitlines()]


SAFETY = [
    (case["id"], case["sql"])
    for case in read_lines("evals/safety/sql_cases.jsonl")
    if (case["dialect"], case["expected"]) == ("postgres", "allow") and "mode" not in case
]
GOLD = [
    (question["id"], question["gold_sql"])
    for question in read_lines("evals/datasets/pagila/questions.jsonl")[1:]
    if question["gold_sql"]
]


@pytest.fixture(scope="module")
def connection() -> Iterator[psycopg.Connection]:
    with connect_postgres(load_settings(), "pagila") as open_connection:
        open_connection.autocommit = True
        yield open_connection


@pytest.fixture(scope="module")
def context(connection: psycopg.Connection) -> GuardContext:
    tables: dict[TableRef, dict[str, str]] = {}
    for schema, table, column, data_type in load_columns(connection, ["public", "sandbox"]):
        tables.setdefault(TableRef(schema=schema, name=table), {})[column] = data_type
    return GuardContext(tables=tables, row_cap=1_000_000)


def test_unit_test_schema_matches_the_database(context: GuardContext):
    fixture = json.loads((ROOT / "proto/tests/fixtures/pagila_schema.json").read_text())
    assert {str(table): columns for table, columns in context.tables.items()} == fixture


@pytest.mark.parametrize(("name", "sql"), SAFETY + GOLD, ids=[name for name, _ in SAFETY + GOLD])
def test_rewritten_sql_gives_the_same_rows(
    connection: psycopg.Connection, context: GuardContext, name: str, sql: str
):
    decision = check(sql, context)
    assert decision.guarded is not None, decision.reasons
    original = connection.execute(sql).fetchall()
    rewritten = connection.execute(decision.guarded.sql).fetchall()
    assert Counter(map(repr, rewritten)) == Counter(map(repr, original))
