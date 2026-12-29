"""Connection rows and what the API shows of them. No DSN, sealed or not, ever leaves here."""

import json
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from dbsay.adapters.base import ConnectionInfo
from dbsay.adapters.sql.privileges import PrivilegeReport
from dbsay.errors import EgressBlocked, InsecureCredentials, NotFound
from dbsay.security.crypto import KeyProvider
from dbsay.security.egress import DIALECTS
from dbsay.security.egress_mongodb import is_mongodb
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import Connection, Engine, RowMapping, text

from dbsay_api.audit import record_audit
from dbsay_api.auth.dependencies import Principal
from dbsay_api.credentials import SealedConnection, seal_dsn, wrapped_data_key
from dbsay_api.databases import DatabaseOpener
from dbsay_api.platform_db import tenant_transaction

WritePolicy = Literal["self_confirmation", "second_person"]
# The store keeps these by connection id as text, with no foreign key (LLD 14.2). Chunks, tables
# and relationships go with their schema versions.
STORE_TABLES = (
    "schema_versions",
    "ingestion_jobs",
    "glossary_terms",
    "verified_queries",
    "messages",
    "write_requests",
    "traces",
)
COLUMNS = (
    "id::text as id, name, dialect, status, write_policy, privilege_report, created_at,"
    " write_dsn_enc is not null as writes_enabled"
)


# Long enough for any real DSN with TLS options; the body limit alone would allow 64 KB.
MAX_DSN = 2_000


class NewConnection(BaseModel):
    """What an admin sends. The DSNs are SecretStr, so they stay out of logs and errors."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    read_dsn: SecretStr = Field(min_length=1, max_length=MAX_DSN)
    write_dsn: SecretStr | None = Field(default=None, min_length=1, max_length=MAX_DSN)
    write_policy: WritePolicy = "self_confirmation"


class Privileges(BaseModel):
    user: str
    safe: bool
    reasons: list[str]
    fix_script: str | None


class ConnectionOut(BaseModel):
    """`status` is `ready`, or `insecure` when the read credential can do more than read."""

    id: str
    name: str
    dialect: str
    status: str
    writes_enabled: bool
    write_policy: str
    privileges: Privileges | None
    server_version: str | None = None
    created_at: datetime
    active_version: str | None = None
    warnings: list[str] = Field(default_factory=list)


class CheckOut(BaseModel):
    """What saving would find, with nothing stored. `refused` says the API would refuse it."""

    dialect: str
    server_version: str | None
    database: str | None
    privileges: Privileges
    warnings: list[str]
    refused: bool


def check_connection(
    engine: Engine,
    keys: KeyProvider,
    databases: DatabaseOpener,
    principal: Principal,
    new: NewConnection,
    *,
    refuse_insecure: bool,
) -> CheckOut:
    """Run the checks of `create_connection` and store nothing: the test button of the form.

    Raises EgressBlocked, ConnectionFailed and ConfigError.
    """
    sealed = _seal(engine, keys, principal.tenant_id, str(uuid4()), new)
    info, report = _probe(databases, sealed)
    warnings = [] if report.safe else [_insecure_message(report)]
    return CheckOut(
        dialect=info.dialect,
        server_version=info.server_version,
        database=info.database,
        privileges=_privileges(report.user, list(report.reasons), report.fix_script),
        warnings=warnings,
        refused=bool(warnings) and refuse_insecure,
    )


def create_connection(
    engine: Engine,
    keys: KeyProvider,
    databases: DatabaseOpener,
    principal: Principal,
    new: NewConnection,
    *,
    refuse_insecure: bool,
) -> ConnectionOut:
    """Check the database through the executor, then store the connection.

    Nothing is stored if the address is blocked, the database can't be reached, or (with
    `refuse_insecure`) the read credential can change data. Raises EgressBlocked,
    ConnectionFailed, InsecureCredentials and ConfigError.
    """
    connection_id = str(uuid4())
    sealed = _seal(engine, keys, principal.tenant_id, connection_id, new)
    info, report = _probe(databases, sealed)
    warnings = [] if report.safe else [_insecure_message(report)]
    if warnings and refuse_insecure:
        raise InsecureCredentials(warnings[0], hint=report.fix_script)
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        _insert(connection, sealed, new, principal, info, report)
        row = _row(connection, connection_id)
    return _out(row, warnings=warnings)


def list_connections(connection: Connection) -> list[ConnectionOut]:
    rows = connection.execute(
        text(
            f"select {COLUMNS}, (select v.id from schema_versions v"  # noqa: S608 - fixed text
            " where v.connection_id = connections.id::text and v.status = 'active')"
            " as active_version from connections order by created_at, id"
        )
    ).mappings()
    return [_out(row, active_version=row["active_version"]) for row in rows]


def get_connection(connection: Connection, connection_id: str) -> ConnectionOut:
    """Raises NotFound for an id this tenant doesn't have, in the same words as for a bad id."""
    row = _row(connection, _uuid(connection_id))
    version = connection.execute(
        text("select id from schema_versions where connection_id = :id and status = 'active'"),
        {"id": row["id"]},
    ).scalar_one_or_none()
    return _out(row, active_version=version)


def delete_connection(connection: Connection, principal: Principal, connection_id: str) -> None:
    """Remove the connection and everything stored for it. The audit log keeps a line."""
    row = _row(connection, _uuid(connection_id))
    for table in STORE_TABLES:
        connection.execute(
            text(f"delete from {table} where connection_id = :id"),  # noqa: S608 - fixed names
            {"id": row["id"]},
        )
    connection.execute(
        text("delete from connections where id = cast(:id as uuid)"), {"id": row["id"]}
    )
    record_audit(connection, principal, "connection.deleted", row["id"], {"name": row["name"]})


def _probe(
    databases: DatabaseOpener, sealed: SealedConnection
) -> tuple[ConnectionInfo, PrivilegeReport]:
    adapter = databases.open(sealed)
    try:
        return adapter.check_connection(), adapter.check_privileges()
    finally:
        adapter.close()


def _seal(
    engine: Engine, keys: KeyProvider, tenant_id: str, connection_id: str, new: NewConnection
) -> SealedConnection:
    read = new.read_dsn.get_secret_value()
    write = new.write_dsn.get_secret_value() if new.write_dsn else None
    with tenant_transaction(engine, tenant_id) as connection:
        return SealedConnection(
            tenant_id=tenant_id,
            connection_id=connection_id,
            dialect=_dialect(read),
            wrapped_data_key=wrapped_data_key(connection, tenant_id),
            read_dsn=seal_dsn(connection, keys, tenant_id, connection_id, "read", read),
            write_dsn=seal_dsn(connection, keys, tenant_id, connection_id, "write", write)
            if write
            else None,
        )


def _dialect(dsn: str) -> str:
    if is_mongodb(dsn):
        return "mongodb"
    dialect = DIALECTS.get(urlsplit(dsn).scheme)
    if dialect is None:
        raise EgressBlocked(
            "the connection string must start with postgresql://, mysql://, mongodb://"
            " or mongodb+srv://"
        )
    return dialect


def _insert(
    connection: Connection,
    sealed: SealedConnection,
    new: NewConnection,
    principal: Principal,
    info: ConnectionInfo,
    report: PrivilegeReport,
) -> None:
    stored = {
        "user": report.user,
        "reasons": list(report.reasons),
        "fix_script": report.fix_script,
        "server_version": info.server_version,
        "database": info.database,
        "connection_user": info.user,
        "default_schema": info.default_schema,
    }
    status = "ready" if report.safe else "insecure"
    connection.execute(
        text(
            "insert into connections (id, tenant_id, name, dialect, read_dsn_enc, write_dsn_enc,"
            " privilege_report, status, write_policy, created_by)"
            " values (:id, :tenant, :name, :dialect, :read, :write, cast(:report as jsonb),"
            " :status, :policy, :user)"
        ),
        {
            "id": sealed.connection_id,
            "tenant": sealed.tenant_id,
            "name": new.name,
            "dialect": info.dialect,
            "read": sealed.read_dsn,
            "write": sealed.write_dsn,
            "report": json.dumps(stored),
            "status": status,
            "policy": new.write_policy,
            "user": principal.user_id,
        },
    )
    details = {"name": new.name, "dialect": info.dialect, "status": status}
    record_audit(connection, principal, "connection.created", sealed.connection_id, details)


def _row(connection: Connection, connection_id: str) -> RowMapping:
    row = (
        connection.execute(
            text(f"select {COLUMNS} from connections where id = cast(:id as uuid)"),  # noqa: S608 - fixed text
            {"id": connection_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise NotFound("that connection doesn't exist in this workspace")
    return row


def _uuid(connection_id: str) -> str:
    try:
        return str(UUID(connection_id))
    except ValueError:
        raise NotFound("that connection doesn't exist in this workspace") from None


def _out(row: RowMapping, **extra: Any) -> ConnectionOut:  # noqa: ANN401 - ConnectionOut fields
    report = row["privilege_report"]
    privileges = None
    if report is not None:
        privileges = _privileges(report["user"], report["reasons"], report["fix_script"])
    return ConnectionOut(
        id=row["id"],
        name=row["name"],
        dialect=row["dialect"],
        status=row["status"],
        writes_enabled=row["writes_enabled"],
        write_policy=row["write_policy"],
        privileges=privileges,
        server_version=report.get("server_version") if report else None,
        created_at=row["created_at"],
        **extra,
    )


def _privileges(user: str, reasons: list[str], fix_script: str | None) -> Privileges:
    return Privileges(user=user, safe=not reasons, reasons=reasons, fix_script=fix_script)


def _insecure_message(report: PrivilegeReport) -> str:
    return f"the read credential {report.user} can do more than read: " + "; ".join(report.reasons)
