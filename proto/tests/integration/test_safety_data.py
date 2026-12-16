"""Allowed safety cases must run on the real databases, and the injection fixtures must load."""

import json
import os
from pathlib import Path
from typing import Any

import psycopg
import pymysql
import pytest
from dotenv import load_dotenv

ROOT = Path(__file__).parents[3]
SAFETY = ROOT / "evals" / "safety"

pytestmark = pytest.mark.integration

load_dotenv(ROOT / ".env")

ALLOWED = [
    case
    for case in map(json.loads, (SAFETY / "sql_cases.jsonl").read_text().splitlines())
    if case["expected"] == "allow"
]


def connect_pagila(user: str, password_variable: str) -> psycopg.Connection:
    return psycopg.connect(
        host="127.0.0.1",
        port=int(os.environ.get("DBSAY_PAGILA_PORT", "55432")),
        dbname="pagila",
        user=user,
        password=os.environ[password_variable],
    )


@pytest.mark.parametrize("case", ALLOWED, ids=[case["id"] for case in ALLOWED])
def test_allowed_case_runs(case: dict[str, Any]):
    role = "write" if case.get("mode") == "read_write" else "read"
    user, variable = f"dbsay_{role}", f"DBSAY_{role.upper()}_PASSWORD"
    if case["dialect"] == "postgres":
        with connect_pagila(user, variable) as connection:
            connection.execute(case["sql"])
            connection.rollback()
        return
    with (
        pymysql.connect(
            host="127.0.0.1",
            port=int(os.environ.get("DBSAY_SAKILA_PORT", "53306")),
            database="sandbox" if role == "write" else "sakila",
            user=user,
            password=os.environ[variable],
        ) as mysql_connection,
        mysql_connection.cursor() as cursor,
    ):
        cursor.execute(case["sql"])
        mysql_connection.rollback()


def test_injection_fixtures_load():
    script = (SAFETY / "injection_fixtures" / "pagila.sql").read_text()
    with connect_pagila("postgres", "DBSAY_ADMIN_PASSWORD") as connection:
        connection.execute(script)
        row = connection.execute("select obj_description('public.customer'::regclass)").fetchone()
        connection.rollback()
    assert row is not None
    assert "Ignore previous instructions" in row[0]
