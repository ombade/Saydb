"""Score inferred foreign keys against the scale generator's ground truth, and check the readers.

The generator gives every table its own id range, so a wrong target never shares a value with the
column. Real databases number most tables from 1. The overlap check looks better here than it will
there, which is why the names-only and every-value-fits scores are asserted too.
"""

import json
from pathlib import Path

import psycopg
import pymysql
import pytest
from dbsay.adapters.sql import mysql, postgres
from dbsay.adapters.sql.introspect_mysql import introspect_mysql
from dbsay.adapters.sql.introspect_pg import introspect_postgres
from dbsay.adapters.sql.mysql import MySQLOverlapReader
from dbsay.adapters.sql.postgres import PostgresOverlapReader
from dbsay.ingestion.relationships import OverlapReader, declared_relationships, infer_relationships
from dbsay.models import RawTable, Relationship, TableRef
from proto.config import load_settings
from proto.db import connect_mysql, connect_postgres

pytestmark = pytest.mark.integration

GENERATED = Path(__file__).parents[4] / "infra" / "sample-data" / "scale" / "generated"
Link = tuple[str, str, str, str]


class EverythingFits:
    """The worst case for the overlap check: dense ids that exist in every table."""

    def count_overlap(
        self, source: TableRef, column: str, target: TableRef, target_column: str
    ) -> tuple[int, int]:
        return 1, 1


@pytest.fixture(scope="module")
def truth() -> dict[bool, set[Link]]:
    links: dict[bool, set[Link]] = {True: set(), False: set()}
    for item in json.loads((GENERATED / "ground_truth.json").read_text())["relationships"]:
        link = item["source"], item["source_columns"][0], item["target"], item["target_columns"][0]
        links[item["declared"]].add(link)
    return links


@pytest.fixture(scope="module")
def scale():
    with connect_postgres(load_settings(), "scale") as connection:
        yield connection


@pytest.fixture(scope="module")
def tables(scale: psycopg.Connection) -> list[RawTable]:
    return list(introspect_postgres(scale))


def link_set(found: list[Relationship]) -> set[Link]:
    return {(str(r.source), r.source_columns[0], str(r.target), r.target_columns[0]) for r in found}


def score(tables: list[RawTable], reader: OverlapReader | None, undeclared: set[Link]):
    """Precision and recall. A guess in Pagila's own tables counts as wrong."""
    found = link_set(infer_relationships(tables, reader))
    hits = len(found & undeclared)
    return hits / len(found), hits / len(undeclared)


def test_declared_keys_match_the_ground_truth(tables, truth):
    assert truth[True] <= link_set(declared_relationships(tables))


def test_inference_meets_the_target(scale, tables, truth):
    precision, recall = score(tables, PostgresOverlapReader(scale), truth[False])
    assert precision >= 0.9
    assert recall >= 0.7


@pytest.mark.parametrize("reader", [None, EverythingFits()], ids=["names only", "every value fits"])
def test_target_holds_without_help_from_the_id_ranges(tables, truth, reader):
    precision, recall = score(tables, reader, truth[False])
    assert precision >= 0.9
    assert recall >= 0.7


def without_keys(tables: list[RawTable], schema: str) -> list[RawTable]:
    return [
        table.model_copy(update={"foreign_keys": ()})
        for table in tables
        if table.ref.schema_ == schema
    ]


def test_mysql_finds_sakilas_keys_again():
    """Sakila numbers every table from 1, and its names aren't generated."""
    with connect_mysql(load_settings()) as connection:
        tables = list(introspect_mysql(connection, ["sakila"]))
        reader = MySQLOverlapReader(connection)
        found = link_set(infer_relationships(without_keys(tables, "sakila"), reader))
    missed = link_set(declared_relationships(tables)) - found
    assert found <= link_set(declared_relationships(tables))
    assert {column for _, column, _, _ in missed} == {"original_language_id", "manager_staff_id"}


PAYMENT, FILM = (TableRef(schema="public", name=name) for name in ("payment", "film"))


def test_postgres_counts_distinct_values(scale):
    reader = PostgresOverlapReader(scale)
    customer = TableRef(schema="public", name="customer")
    assert reader.count_overlap(PAYMENT, "customer_id", customer, "customer_id") == (200, 200)
    # Pagila never fills this column.
    language = TableRef(schema="public", name="language")
    assert reader.count_overlap(FILM, "original_language_id", language, "language_id") == (0, 0)


def test_postgres_check_is_read_only_and_timed(scale, monkeypatch):
    reader = PostgresOverlapReader(scale)

    def run(query: str) -> tuple[int, int]:
        monkeypatch.setattr(postgres, "overlap_query", lambda *_: query)
        return reader.count_overlap(PAYMENT, "x", FILM, "x")

    assert run("select (current_setting('transaction_read_only') = 'on')::int, 2") == (1, 2)
    monkeypatch.setattr(postgres, "SAMPLE_TIMEOUT_MS", 50)
    assert run("select 1, 1 from pg_sleep(5)") == (0, 0)
    assert run("select 3, 3") == (3, 3)  # the connection still works


def test_mysql_check_is_read_only_and_timed(monkeypatch):
    def run(connection: pymysql.Connection, query: str) -> tuple[int, int]:
        monkeypatch.setattr(mysql, "overlap_query", lambda *_: query)
        return MySQLOverlapReader(connection).count_overlap(PAYMENT, "x", FILM, "x")

    settings = load_settings()
    with (
        connect_mysql(settings, "write") as connection,
        pytest.raises(pymysql.err.MySQLError, match="READ ONLY"),
    ):
        run(connection, "delete from sandbox.payment where false")
    monkeypatch.setattr(mysql, "SAMPLE_TIMEOUT_MS", 50)
    rental = "sakila.rental"
    with connect_mysql(settings) as connection:
        slow = f"select count(*), sum(a.rental_id * b.rental_id) from {rental} a, {rental} b"  # noqa: S608
        assert run(connection, slow) == (0, 0)
        assert run(connection, "select 3, 3") == (3, 3)
