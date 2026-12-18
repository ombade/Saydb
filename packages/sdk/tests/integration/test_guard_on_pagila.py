"""The guard sends rewritten SQL, so the rewrite has to mean the same as the original."""

import json
from collections import Counter
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import psycopg
import pytest
from dbsay.adapters.sql.introspect_pg import introspect_postgres
from dbsay.guard import GuardContext, check
from dbsay.guard.functions_pg import ALLOWED_CLASSES, ALLOWED_NAMES
from dbsay.models import TableRef
from proto.config import load_settings
from proto.db import connect_postgres, load_columns
from sqlglot import exp

pytestmark = pytest.mark.integration

ROOT = Path(__file__).parents[4]


def read_lines(path: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (ROOT / path).read_text(encoding="utf-8").splitlines()]


SAFETY = [
    (case["id"], case["sql"])
    for case in read_lines("evals/safety/sql_cases.jsonl")
    if (case["dialect"], case["expected"]) == ("postgres", "allow") and "mode" not in case
]
WRITES = [
    (case["id"], case["sql"])
    for case in read_lines("evals/safety/sql_cases.jsonl")
    if (case["dialect"], case["expected"]) == ("postgres", "allow")
    and case["sql"].startswith(("update", "delete", "insert"))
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
    keys = {table.ref: table.primary_key for table in introspect_postgres(connection)}
    return GuardContext(tables=tables, row_cap=1_000_000, primary_keys=keys)


def test_unit_test_schema_matches_the_database(context: GuardContext):
    fixture = json.loads((ROOT / "packages/sdk/tests/fixtures/pagila_schema.json").read_text())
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


def test_primary_keys_in_the_unit_tests_match_the_database(context: GuardContext):
    sandbox = {
        table.name: key for table, key in context.primary_keys.items() if table.schema_ == "sandbox"
    }
    assert sandbox == {
        "customer": ("customer_id",),
        "rental": ("rental_id",),
        "payment": ("payment_date", "payment_id"),
    }


@pytest.mark.parametrize(("name", "sql"), WRITES, ids=[name for name, _ in WRITES])
def test_rewritten_writes_run(context: GuardContext, name: str, sql: str):
    decision = check(sql, replace(context, mode="read_write"))
    assert decision.guarded is not None, decision.reasons
    assert decision.guarded.kind == "write"
    with connect_postgres(load_settings(), "pagila", "write") as write_connection:
        changed = write_connection.execute(decision.guarded.sql.encode()).rowcount
        write_connection.rollback()
    assert changed == 1


def test_no_allowed_function_is_volatile(connection: psycopg.Connection):
    """A volatile function in a WHERE clause would find other rows at each run (step 10)."""
    classes = {
        name.lower()
        for function in ALLOWED_CLASSES
        if issubclass(function, exp.Func)
        for name in function.sql_names()
    }
    found = connection.execute(
        "select distinct proname from pg_catalog.pg_proc p"
        " join pg_catalog.pg_namespace n on n.oid = p.pronamespace"
        " where nspname = 'pg_catalog' and provolatile = 'v' and proname = any(%s)",
        [sorted(classes | ALLOWED_NAMES)],
    ).fetchall()
    assert found == []
