"""Pick the adapter for a connection string, with every connection going through egress."""

import hashlib
from functools import partial
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import psycopg
from pydantic import SecretStr

from dbsay.adapters.base import DatabaseAdapter
from dbsay.adapters.sql.postgres import PostgresAdapter
from dbsay.config import EgressConfig
from dbsay.errors import ConfigError
from dbsay.security.egress import open_mysql, open_postgres, resolve_and_check

if TYPE_CHECKING:
    import pymysql


def open_adapter(
    read_dsn: SecretStr, write_dsn: SecretStr | None, egress: EgressConfig
) -> DatabaseAdapter:
    """Check both connection strings now; each connection resolves and checks its host again.

    A database whose address changes, after a failover for example, is then followed, and every
    address it gets is checked. Raises EgressBlocked, ConnectionFailed or ConfigError.
    """
    read = read_dsn.get_secret_value()
    write = write_dsn.get_secret_value() if write_dsn else None
    target = resolve_and_check(read, egress)
    if write is not None and resolve_and_check(write, egress).dialect != target.dialect:
        raise ConfigError("the read and write connection strings are for different databases")
    if target.dialect == "postgres":
        return PostgresAdapter(
            partial(_postgres, read, egress), partial(_postgres, write, egress) if write else None
        )
    try:
        from dbsay.adapters.sql.mysql import MySQLAdapter
    except ImportError:
        hint = "pip install 'dbsay[mysql]'"
        raise ConfigError("MySQL needs an extra package", hint=hint) from None
    return MySQLAdapter(
        partial(_mysql, read, egress), partial(_mysql, write, egress) if write else None
    )


def connection_id(read_dsn: SecretStr) -> str:
    """Name a database by where it is and who reads it, never by the password."""
    parts = urlsplit(read_dsn.get_secret_value())
    name = f"{parts.scheme}|{parts.hostname}|{parts.port}|{parts.path}|{parts.username}"
    return hashlib.sha256(name.encode()).hexdigest()[:16]


def _postgres(dsn: str, egress: EgressConfig) -> psycopg.Connection:
    return open_postgres(resolve_and_check(dsn, egress), egress)


def _mysql(dsn: str, egress: EgressConfig) -> "pymysql.Connection":
    return open_mysql(resolve_and_check(dsn, egress), egress)
