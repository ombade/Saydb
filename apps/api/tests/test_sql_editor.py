"""The checks before typed SQL runs, without a database. test_sql_api.py runs them for real."""

import json
from pathlib import Path
from typing import Any

import pytest
from dbsay.adapters.base import ConnectionInfo
from dbsay.guard import GuardContext, check
from dbsay.models import ColumnRecord, Dialect, TableRecord, TableRef
from dbsay.pipeline.orchestrator import Catalog
from dbsay_api.connections.sql_editor import HINTS, SqlIn, SqlRefused, cell, editor_context
from pydantic import ValidationError

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parents[3]
FIXTURES = ROOT / "packages/sdk/tests/fixtures"
CASES = [
    json.loads(line) for line in (ROOT / "evals/safety/sql_cases.jsonl").read_text().splitlines()
]
FILES = {"postgres": "pagila_schema.json", "mysql": "sakila_schema.json"}
SCHEMAS: dict[str, dict[str, dict[str, str]]] = {
    dialect: json.loads((FIXTURES / file).read_text()) for dialect, file in FILES.items()
}
KEYS = json.loads((FIXTURES / "pagila_keys.json").read_text())


def table_ref(name: str) -> TableRef:
    schema, _, table = name.partition(".")
    return TableRef(schema=schema, name=table)


def info(dialect: Dialect) -> ConnectionInfo:
    default = "public" if dialect == "postgres" else "sakila"
    return ConnectionInfo(dialect, "", "", "", default)


def catalog(dialect: Dialect) -> Catalog:
    records = [
        TableRecord(
            ref=table_ref(name),
            kind="table",
            columns=tuple(
                ColumnRecord(name=column, data_type=kind, nullable=True)
                for column, kind in columns.items()
            ),
            primary_key=tuple(KEYS.get(name, {}).get("primary_key", ()))
            if dialect == "postgres"
            else (),
            struct_hash="x",
        )
        for name, columns in SCHEMAS[dialect].items()
    ]
    return Catalog(records, [])


CATALOGS: dict[Dialect, Catalog] = {"postgres": catalog("postgres"), "mysql": catalog("mysql")}


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_every_safety_case_gets_the_guards_verdict(case: dict[str, Any]):
    """The editor only reads, so the cases for write mode are compared in read-only mode."""
    dialect: Dialect = case["dialect"]
    names = frozenset(SCHEMAS[dialect]) - set(case.get("denied_tables", []))
    direct = check(
        case["sql"],
        GuardContext(
            tables={table_ref(name): columns for name, columns in SCHEMAS[dialect].items()},
            allowed_tables=frozenset(table_ref(name) for name in names),
            default_schema=info(dialect).default_schema,
            dialect=dialect,
        ),
    )

    typed = check(
        SqlIn(sql=case["sql"]).sql, editor_context(CATALOGS[dialect], info(dialect), names)
    )

    assert (typed.ok, typed.rule, typed.reasons) == (direct.ok, direct.rule, direct.reasons)
    assert (typed.guarded and typed.guarded.sql) == (direct.guarded and direct.guarded.sql)
    if "mode" not in case:
        assert typed.ok == (case["expected"] == "allow")
    if not typed.ok:
        assert typed.rule in HINTS


def test_no_grants_means_no_tables_and_an_admin_has_them_all():
    found = CATALOGS["postgres"]

    analyst = check("select title from film", editor_context(found, info("postgres"), frozenset()))
    admin = check("select title from film", editor_context(found, info("postgres"), None))

    assert analyst.rule == "table"
    assert admin.ok


@pytest.mark.parametrize(
    "sql",
    [
        "update film set title = 'x' where film_id = 1",
        "truncate film",
        "alter table film add column x int",
        "with d as (delete from film returning *) select * from d",
        "select * into copied from film",
    ],
)
def test_the_hint_for_a_change_points_to_ask(sql: str):
    context = editor_context(CATALOGS["postgres"], info("postgres"), None)

    refused = SqlRefused(check(sql, context))

    assert refused.hint is not None
    assert "describe the change in Ask" in refused.hint


def test_a_nul_character_is_refused():
    with pytest.raises(ValidationError, match="NUL"):
        SqlIn(sql="select 'a\0b'")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        (True, True),
        (1.5, 1.5),
        (float("inf"), "inf"),
        (b"\x01", "\\x01"),
        ([1, float("nan")], [1, "nan"]),
        ({"a": {"b": float("nan")}}, {"a": {"b": "nan"}}),
    ],
)
def test_cells_are_values_json_can_hold(value: object, expected: object):
    assert cell(value) == expected
