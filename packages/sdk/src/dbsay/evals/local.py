"""The local sample databases and the eval model, for the harness and the tests.

Nothing here is for a real customer database: it reads passwords from the repo's .env and
connects without the egress guard, as the admin where a test needs it (CLAUDE.md, rule 1).
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import psycopg
import pymysql
from dotenv import dotenv_values
from pydantic import SecretStr

from dbsay.config import LLMConfig
from dbsay.errors import ConfigError

if TYPE_CHECKING:
    from pymongo import MongoClient

    from dbsay.adapters.mongodb.adapter import MongoDBAdapter

Role = Literal["read", "write", "admin"]
SqlDatabase = Literal["pagila", "scale", "sakila"]
Database = Literal["pagila", "scale", "sakila", "shop"]  # shop is on MongoDB
Server = Literal["pagila", "scale", "sakila", "mongo"]

# packages/sdk/src/dbsay/evals/local.py -> the repo; DBSAY_REPO_ROOT for a checkout elsewhere
REPO_ROOT = Path(os.environ.get("DBSAY_REPO_ROOT") or Path(__file__).parents[5])
LLM_CACHE = REPO_ROOT / ".cache" / "llm"
DEFAULT_PORTS: dict[Server, int] = {
    "pagila": 55432,
    "scale": 55433,
    "sakila": 53306,
    "mongo": 57017,
}
USERS: dict[Role, str] = {"read": "dbsay_read", "write": "dbsay_write", "admin": "postgres"}


@dataclass(frozen=True)
class Settings:
    """Ports and passwords. Passwords are left out of repr so they can't end up in a notebook."""

    ports: Mapping[Server, int]
    passwords: Mapping[Role, str] = field(repr=False)


def load_settings(env_file: Path = REPO_ROOT / ".env") -> Settings:
    """Read .env, with real environment variables taking precedence.

    Raises RuntimeError naming the missing variable if a password isn't set.
    """
    values = {**dotenv_values(env_file), **os.environ}

    def password(role: Role) -> str:
        name = f"DBSAY_{role.upper()}_PASSWORD"
        value = values.get(name)
        if not value:
            raise RuntimeError(f"{name} is not set. Run `make setup` to create .env.")
        return value

    return Settings(
        ports={
            database: int(values.get(f"DBSAY_{database.upper()}_PORT") or default)
            for database, default in DEFAULT_PORTS.items()
        },
        passwords={
            "read": password("read"),
            "write": password("write"),
            "admin": password("admin"),
        },
    )


def connect_postgres(
    settings: Settings, database: Literal["pagila", "scale"], role: Role = "read"
) -> psycopg.Connection:
    return psycopg.connect(
        host="127.0.0.1",
        port=settings.ports[database],
        dbname=database,
        user=USERS[role],
        password=settings.passwords[role],
        options="-c timezone=UTC",
    )


def connect_mysql(settings: Settings, role: Role = "read") -> pymysql.Connection:
    """Connect to Sakila. The write role starts in the sandbox, the only place it can see."""
    return pymysql.connect(
        host="127.0.0.1",
        port=settings.ports["sakila"],
        database="sandbox" if role == "write" else "sakila",
        user="root" if role == "admin" else USERS[role],
        password=settings.passwords[role],
        init_command="set time_zone = '+00:00'",
    )


def connect(
    settings: Settings, database: SqlDatabase, role: Role = "read"
) -> psycopg.Connection | pymysql.Connection:
    if database == "sakila":
        return connect_mysql(settings, role)
    return connect_postgres(settings, database, role)


def connect_mongodb(settings: Settings, role: Role = "read") -> "MongoClient[dict[str, Any]]":
    # Imported here, because pymongo is an extra.
    from pymongo import MongoClient

    return MongoClient(
        "127.0.0.1",
        settings.ports["mongo"],
        directConnection=True,  # the member calls itself mongo:27017
        username="admin" if role == "admin" else USERS[role],
        password=settings.passwords[role],
        tz_aware=True,
    )


def shop_adapter(settings: Settings) -> "MongoDBAdapter":
    """The MongoDB shop, with the read credential."""
    from dbsay.adapters.mongodb.adapter import MongoDBAdapter

    return MongoDBAdapter("shop", partial(connect_mongodb, settings))


def load_columns(connection: psycopg.Connection, schemas: list[str]) -> list[tuple[str, ...]]:
    """Return (schema, table, column, type) for every column."""
    return connection.execute(
        "select table_schema, table_name, column_name, data_type"
        " from information_schema.columns where table_schema = any(%s)"
        " order by table_schema, table_name, ordinal_position",
        [schemas],
    ).fetchall()


def load_llm_config(env_file: Path = REPO_ROOT / ".env") -> LLMConfig:
    """The eval model (ADR 0001). Reads GROQ_KEY from the environment or .env.

    Raises ConfigError if there is none.
    """
    key = os.environ.get("GROQ_KEY") or dotenv_values(env_file).get("GROQ_KEY")
    if not key:
        raise ConfigError("GROQ_KEY is not set", hint="Create a key at Groq and put it in .env.")
    return LLMConfig(
        base_url="https://api.groq.com/openai/v1",
        api_key=SecretStr(key),
        model="openai/gpt-oss-120b",
        small_model="openai/gpt-oss-20b",
    )
