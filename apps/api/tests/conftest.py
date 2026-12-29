"""Fixtures for tests against the local platform database (`make up`)."""

import os
import secrets
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
from dotenv import dotenv_values
from platform_urls import PlatformUrls
from psycopg import sql

ENV_FILE = Path(__file__).parents[3] / ".env"


def _values() -> dict[str, str | None]:
    return {**dotenv_values(ENV_FILE), **os.environ}


def _url(user: str, password: str, port: int, database: str) -> str:
    return f"postgresql+psycopg://{user}:{password}@127.0.0.1:{port}/{database}"


def _on_neon(values: dict[str, str | None]) -> Iterator[PlatformUrls]:
    """A new database in the demo's Neon project (P4-04), next to the one the demo uses.

    Neon's owner role isn't a superuser, so it can't give the database to dbsay_owner; it lets
    dbsay_owner create tables in it instead, as scripts/setup_neon.py does.
    """
    name = f"platform_test_{secrets.token_hex(4)}"

    def on(variable: str, database: str) -> str:
        parts = urlsplit(str(values[variable]))
        return urlunsplit(parts._replace(path=f"/{database}"))

    admin_url = str(values["DBSAY_DEPLOY_PLATFORM_ADMIN_URL"])
    database = sql.Identifier(name)
    with psycopg.connect(admin_url, autocommit=True) as connection:
        connection.execute(sql.SQL("create database {}").format(database))
    try:
        with psycopg.connect(
            on("DBSAY_DEPLOY_PLATFORM_ADMIN_URL", name), autocommit=True
        ) as connection:
            connection.execute("create extension vector")
            connection.execute("revoke all on schema public from public")
            connection.execute("grant usage, create on schema public to dbsay_owner")
            connection.execute("grant usage on schema public to dbsay_app")
        yield PlatformUrls(
            owner=on("DBSAY_DEPLOY_MIGRATION_URL", name),
            app=on("DBSAY_DEPLOY_DATABASE_URL", name),
            admin=on("DBSAY_DEPLOY_PLATFORM_ADMIN_URL", name),
            name=name,
        )
    finally:
        with psycopg.connect(admin_url, autocommit=True) as connection:
            connection.execute(sql.SQL("drop database {} with (force)").format(database))


@pytest.fixture(scope="module")
def platform_database() -> Iterator[PlatformUrls]:
    """A new, empty database on the platform server, owned by dbsay_owner, dropped afterwards.

    With DBSAY_TEST_ON_NEON=1 in the environment it is made in the demo's Neon project.
    """
    values = _values()
    if os.environ.get("DBSAY_TEST_ON_NEON") == "1":
        yield from _on_neon(values)
        return
    port = int(values.get("DBSAY_PLATFORM_PORT") or 55434)
    admin_password = str(values["DBSAY_ADMIN_PASSWORD"])

    def admin(database: str) -> psycopg.Connection:
        return psycopg.connect(
            host="127.0.0.1",
            port=port,
            user="postgres",
            password=admin_password,
            dbname=database,
            autocommit=True,
        )

    name = f"platform_test_{secrets.token_hex(4)}"
    with admin("platform") as connection:
        connection.execute(
            sql.SQL("create database {} owner dbsay_owner").format(sql.Identifier(name))
        )
        connection.execute(
            sql.SQL("grant connect on database {} to dbsay_app").format(sql.Identifier(name))
        )
    with admin(name) as connection:
        connection.execute("create extension vector")
        connection.execute("revoke all on schema public from public")
        connection.execute("grant usage on schema public to dbsay_app")
    try:
        yield PlatformUrls(
            owner=_url("dbsay_owner", str(values["DBSAY_PLATFORM_OWNER_PASSWORD"]), port, name),
            app=_url("dbsay_app", str(values["DBSAY_PLATFORM_APP_PASSWORD"]), port, name),
            admin=_url("postgres", admin_password, port, name),
            name=name,
        )
    finally:
        with admin("platform") as connection:
            connection.execute(
                sql.SQL("drop database {} with (force)").format(sql.Identifier(name))
            )
