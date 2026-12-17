"""The scale database: hundreds of distractor tables, readable and not writable by dbsay_read."""

import os
from pathlib import Path

import psycopg
import pytest
from dotenv import load_dotenv

pytestmark = pytest.mark.integration

load_dotenv(Path(__file__).parents[4] / ".env")


@pytest.fixture(scope="module")
def connection():
    with psycopg.connect(
        host="127.0.0.1",
        port=int(os.environ.get("DBSAY_SCALE_PORT", "55433")),
        dbname="scale",
        user="dbsay_read",
        password=os.environ["DBSAY_READ_PASSWORD"],
        autocommit=True,
    ) as open_connection:
        yield open_connection


def test_read_role_sees_800_tables(connection: psycopg.Connection):
    row = connection.execute(
        "select count(*) from information_schema.tables"
        " where table_schema not in ('pg_catalog', 'information_schema')"
    ).fetchone()
    assert row is not None
    assert row[0] >= 800


def test_pagila_and_distractors_are_both_there(connection: psycopg.Connection):
    assert connection.execute("select count(*) from public.payment").fetchone() == (16049,)
    assert connection.execute("select count(*) from billing.payments").fetchone() == (30,)


def test_read_role_cannot_write(connection: psycopg.Connection):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        connection.execute("delete from crm.customers where false")
