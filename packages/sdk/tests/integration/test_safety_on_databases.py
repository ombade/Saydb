"""Allowed safety cases must run on the real databases, and the injection fixtures must load."""

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pymysql
import pytest
from dbsay.adapters.mongodb.introspect import introspect_mongodb
from dbsay.adapters.mongodb.values import decode
from dbsay.ingestion.hashing import structural_hash
from dotenv import load_dotenv
from mongo_shop import check_case, read_cases, shop_tables
from pymongo import MongoClient

ROOT = Path(__file__).parents[4]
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


MONGO_ALLOWED = [case for case in read_cases() if case["expected"] == "allow"]


@pytest.fixture(scope="module")
def shop() -> Iterator[Any]:
    port = os.environ.get("DBSAY_MONGO_PORT", "57017")
    with MongoClient[dict[str, Any]](
        f"mongodb://127.0.0.1:{port}/?directConnection=true",
        username="dbsay_read",
        password=os.environ["DBSAY_READ_PASSWORD"],
    ) as client:
        yield client["shop"]


@pytest.mark.parametrize("case", MONGO_ALLOWED, ids=[case["id"] for case in MONGO_ALLOWED])
def test_allowed_pipeline_runs(shop: Any, case: dict[str, Any]):
    guarded = check_case(case).guarded
    assert guarded is not None
    query = json.loads(guarded.sql)
    found = list(shop[query["collection"]].aggregate(decode(query["pipeline"]), maxTimeMS=10_000))
    assert len(found) <= 1_001
    assert found or case["id"] in ("mongo-ok-regex", "mongo-ok-dollar-text")


def test_the_fixture_is_current(shop: Any):
    """The unit tests check pipelines against a stored copy of the shop's fields."""
    stored = {table.ref.name: table for table in shop_tables()}
    found = {table.ref.name: table for table in introspect_mongodb(shop.client, ["shop"])}
    assert found.keys() == stored.keys()
    for name, table in found.items():
        assert structural_hash(table) == structural_hash(stored[name])
