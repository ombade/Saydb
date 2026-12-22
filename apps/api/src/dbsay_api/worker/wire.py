"""How executor arguments and answers travel as JSON (Celery accepts nothing else).

Errors come back as data, not as raised exceptions: Celery rebuilds an exception from its class
name, and a class it can't import arrives as something else. Only error classes from
`dbsay.errors` are rebuilt; anything else comes back as ConnectionFailed naming its type.
"""

import base64
import inspect
from collections.abc import Mapping
from dataclasses import asdict
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Literal, cast
from uuid import UUID

from dbsay import errors
from dbsay.adapters.base import ConnectionInfo, ExplainResult, ReadLimits, ReadResult
from dbsay.adapters.sql.privileges import PrivilegeReport
from dbsay.errors import ConnectionFailed, DbSayError, QueryFailed
from dbsay.guard import GuardContext, TableRef
from dbsay.writes.models import WriteLimits

from dbsay_api.credentials import SealedConnection

Envelope = dict[str, Any]
# Kombu's JSON carries these as they are; anything else in a row is sent as text.
PLAIN = (str, int, float, bool, datetime, date, time, Decimal, UUID)
ERROR_CLASSES: dict[str, type[DbSayError]] = {
    name: value
    for name, value in vars(errors).items()
    if inspect.isclass(value) and issubclass(value, DbSayError)
}


def sealed_to_wire(sealed: SealedConnection) -> dict[str, Any]:
    return {
        "tenant_id": sealed.tenant_id,
        "connection_id": sealed.connection_id,
        "dialect": sealed.dialect,
        "wrapped_data_key": _b64(sealed.wrapped_data_key),
        "read_dsn": _b64(sealed.read_dsn),
        "write_dsn": _b64(sealed.write_dsn) if sealed.write_dsn is not None else None,
    }


def sealed_from_wire(data: Mapping[str, Any]) -> SealedConnection:
    write = data["write_dsn"]
    return SealedConnection(
        tenant_id=str(data["tenant_id"]),
        connection_id=str(data["connection_id"]),
        dialect=str(data["dialect"]),
        wrapped_data_key=base64.b64decode(data["wrapped_data_key"]),
        read_dsn=base64.b64decode(data["read_dsn"]),
        write_dsn=base64.b64decode(write) if write is not None else None,
    )


def context_to_wire(context: GuardContext) -> dict[str, Any]:
    """Everything but `key_facts`: the executor's second check leaves out the fan-out check,
    which is about correct answers, not about what may run. The API's check ran it."""
    allowed = context.allowed_tables
    return {
        "tables": [
            {**_ref(table), "columns": dict(columns)} for table, columns in context.tables.items()
        ],
        "allowed_tables": None if allowed is None else [_ref(table) for table in allowed],
        "mode": context.mode,
        "default_schema": context.default_schema,
        "row_cap": context.row_cap,
        "primary_keys": [
            {**_ref(table), "columns": list(key)} for table, key in context.primary_keys.items()
        ],
        "dialect": context.dialect,
    }


def context_from_wire(data: Mapping[str, Any]) -> GuardContext:
    allowed = data["allowed_tables"]
    return GuardContext(
        tables={_table(item): dict(item["columns"]) for item in data["tables"]},
        allowed_tables=None if allowed is None else frozenset(_table(item) for item in allowed),
        mode=cast(Literal["read_only", "read_write"], data["mode"]),
        default_schema=str(data["default_schema"]),
        row_cap=int(data["row_cap"]),
        primary_keys={_table(item): tuple(item["columns"]) for item in data["primary_keys"]},
        dialect=data["dialect"],
    )


def read_limits_from_wire(data: Mapping[str, Any]) -> ReadLimits:
    return ReadLimits(**data)


def write_limits_from_wire(data: Mapping[str, Any]) -> WriteLimits:
    return WriteLimits(**data)


def limits_to_wire(limits: ReadLimits | WriteLimits) -> dict[str, Any]:
    return asdict(limits)


def read_result_to_wire(result: ReadResult) -> dict[str, Any]:
    return {
        "columns": list(result.columns),
        "rows": [[plain(value) for value in row] for row in result.rows],
        "truncated": result.truncated,
        "elapsed_ms": result.elapsed_ms,
    }


def read_result_from_wire(data: Mapping[str, Any]) -> ReadResult:
    return ReadResult(
        columns=tuple(data["columns"]),
        rows=[tuple(row) for row in data["rows"]],
        truncated=bool(data["truncated"]),
        elapsed_ms=float(data["elapsed_ms"]),
    )


def info_from_wire(data: Mapping[str, Any]) -> ConnectionInfo:
    return ConnectionInfo(**data)


def explain_from_wire(data: Mapping[str, Any]) -> ExplainResult:
    return ExplainResult(**data)


def privileges_to_wire(report: PrivilegeReport) -> dict[str, Any]:
    return {**asdict(report), "reasons": list(report.reasons)}


def privileges_from_wire(data: Mapping[str, Any]) -> PrivilegeReport:
    return PrivilegeReport(
        user=str(data["user"]), reasons=tuple(data["reasons"]), fix_script=data["fix_script"]
    )


def plain(value: object) -> object:
    """A value Kombu's JSON can carry. Bytes go as Postgres writes them, others as text."""
    if value is None or isinstance(value, PLAIN):
        return value
    if isinstance(value, bytes | bytearray | memoryview):
        return "\\x" + bytes(value).hex()
    if isinstance(value, list | tuple):
        return [plain(item) for item in value]
    if isinstance(value, dict):
        return {str(key): plain(item) for key, item in value.items()}
    return str(value)


def ok(value: object) -> Envelope:
    return {"ok": value}


def failure(error: DbSayError) -> Envelope:
    """The error as data. Its message is already scrubbed: adapters only raise scrubbed ones."""
    return {
        "error": {
            "type": type(error).__name__,
            "message": error.message,
            "hint": error.hint,
            "sqlstate": getattr(error, "sqlstate", None),
        }
    }


def unexpected(error: BaseException) -> Envelope:
    """The type only: the text of an unexpected error may quote a DSN or a row."""
    message = f"the executor failed with {type(error).__name__}"
    return failure(ConnectionFailed(message))


def unwrap(envelope: Envelope) -> Any:  # noqa: ANN401 - each task answers its own shape
    """Return the answer, or raise the error it carries."""
    if "ok" in envelope:
        return envelope["ok"]
    error = envelope["error"]
    kind = ERROR_CLASSES.get(str(error["type"]), ConnectionFailed)
    if kind is QueryFailed:
        raise QueryFailed(error["message"], error["hint"], sqlstate=error["sqlstate"])
    raise kind(error["message"], error["hint"])


def _ref(table: TableRef) -> dict[str, str]:
    return {"schema": table.schema_, "name": table.name}


def _table(item: Mapping[str, Any]) -> TableRef:
    return TableRef(schema=item["schema"], name=item["name"])


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")
