"""The privilege check against the real roles, and the fix scripts it hands out."""

import secrets
from collections.abc import Iterator

import psycopg
import pymysql
import pytest
from dbsay.adapters.sql.privileges import (
    check_mysql,
    check_postgres,
    mysql_fix_script,
    postgres_fix_script,
)
from proto.config import Role, Settings, load_settings
from proto.db import connect_mysql, connect_postgres

pytestmark = pytest.mark.integration

TEST_ROLE = "dbsay_fix_script_test"


@pytest.fixture(scope="module")
def settings() -> Settings:
    return load_settings()


@pytest.fixture
def pg_admin(settings: Settings) -> Iterator[psycopg.Connection]:
    with connect_postgres(settings, "pagila", "admin") as connection:
        yield connection
        connection.rollback()


def test_postgres_read_role_is_clean(settings: Settings):
    for database in ("pagila", "scale"):
        with connect_postgres(settings, database) as connection:
            report = check_postgres(connection)
        assert (report.user, report.reasons, report.fix_script) == ("dbsay_read", (), None)
        assert report.safe


def test_postgres_admin_is_unsafe(pg_admin: psycopg.Connection):
    report = check_postgres(pg_admin)
    reasons = "\n".join(report.reasons)
    assert not report.safe
    for expected in (
        "is a superuser",
        "can create roles",
        "can read server files",
        "can change rows in",
        "can create objects in",
    ):
        assert expected in reasons
    assert report.fix_script is not None
    assert 'grant select on all tables in schema "public"' in report.fix_script


def test_postgres_write_role_is_unsafe(settings: Settings):
    with connect_postgres(settings, "pagila", "write") as connection:
        report = check_postgres(connection)
    assert "can change rows in 3 tables: sandbox.customer, sandbox.payment" in report.reasons[0]


@pytest.mark.parametrize(
    ("grant", "expected"),
    [
        ("grant update (active) on customer to {role}", "can change rows in 1 tables"),
        ("grant usage on sequence customer_customer_id_seq to {role}", "can advance 1 sequences"),
        ("grant create on schema public to {role}", "can create objects in 1 schemas: public"),
        ("grant pg_execute_server_program to {role}", "can run programs on the server"),
        ("grant postgres to {role} with inherit false", "is a superuser"),
    ],
)
def test_postgres_single_extra_grant_is_found(
    pg_admin: psycopg.Connection, grant: str, expected: str
):
    # All of this is rolled back, including the role.
    pg_admin.execute(postgres_fix_script("pagila", ["public"], TEST_ROLE).encode())
    pg_admin.execute(grant.format(role=TEST_ROLE).encode())
    pg_admin.execute(f"set local role {TEST_ROLE}".encode())
    assert any(reason.startswith(expected) for reason in check_postgres(pg_admin).reasons)


def test_postgres_fix_script_makes_a_clean_role(pg_admin: psycopg.Connection):
    pg_admin.execute(postgres_fix_script("pagila", ["public", "sandbox"], TEST_ROLE).encode())
    pg_admin.execute(f"set local role {TEST_ROLE}".encode())
    assert check_postgres(pg_admin).reasons == ()
    assert pg_admin.execute("select count(*) from sandbox.rental").fetchone() == (16044,)


@pytest.mark.parametrize(
    ("role", "expected"),
    [("read", None), ("write", "has INSERT, UPDATE, DELETE on sandbox."), ("admin", "has ")],
)
def test_mysql_roles(settings: Settings, role: Role, expected: str | None):
    with connect_mysql(settings, role) as connection:
        report = check_mysql(connection)
    if expected is None:
        assert report.reasons == ()
        assert report.fix_script is None
    else:
        assert report.reasons[0].startswith(expected)
        assert report.fix_script is not None
        assert "`sandbox`.*" in report.fix_script
        assert "`mysql`.*" not in report.fix_script


def test_mysql_fix_script_makes_a_clean_user(settings: Settings):
    password = secrets.token_hex(16)
    script = mysql_fix_script(["sakila"], TEST_ROLE).replace("<choose a password>", password)
    with connect_mysql(settings, "admin") as admin, admin.cursor() as cursor:
        cursor.execute(f"drop user if exists {TEST_ROLE}")
        try:
            for statement in script.split(";\n"):
                if statement.strip():
                    cursor.execute(statement)
            with pymysql.connect(
                host="127.0.0.1",
                port=settings.ports["sakila"],
                user=TEST_ROLE,
                password=password,
                database="sakila",
            ) as connection:
                assert check_mysql(connection).reasons == ()
        finally:
            cursor.execute(f"drop user if exists {TEST_ROLE}")
