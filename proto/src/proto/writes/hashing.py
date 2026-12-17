"""Hashes that tie an approval to one statement and one set of rows (LLD 11.1, 11.2)."""

import hashlib
import json
from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from ipaddress import (
    IPv4Address,
    IPv4Interface,
    IPv4Network,
    IPv6Address,
    IPv6Interface,
    IPv6Network,
)
from typing import Any
from uuid import UUID

from dbsay.errors import GuardRejected
from dbsay.guard import GuardedQuery

TEXT_FORM_TYPES = (
    UUID,
    IPv4Address,
    IPv4Interface,
    IPv4Network,
    IPv6Address,
    IPv6Interface,
    IPv6Network,
)


def hash_sql(guarded: GuardedQuery) -> str:
    """Hash the exact SQL that will run, and the schema its unqualified names refer to."""
    return _sha256(_encode(["write", guarded.default_schema, guarded.sql]))


def hash_ids(columns: Sequence[str], keys: Iterable[Sequence[Any]]) -> str:
    """Hash a set of primary keys, in any order.

    Each key becomes one line of ASCII JSON with a type next to every value. JSON escapes quotes,
    newlines and NULs, so no value can look like the end of another. Raises GuardRejected for a
    type that has no exact text form here.
    """
    lines = sorted(_encode([_tagged(value) for value in key]) for key in keys)
    return _sha256("\n".join([_encode(list(columns)), *lines]))


def _encode(value: Any) -> str:  # noqa: ANN401 - anything JSON can hold
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def _tagged(value: Any) -> list[Any]:  # noqa: ANN401 - whatever the driver returns
    # bool is an int and datetime is a date in Python, so the order of these checks matters.
    if value is None or isinstance(value, bool | str):
        return [type(value).__name__, value]
    if isinstance(value, int):
        return ["int", str(int(value))]
    if isinstance(value, Decimal):
        return ["decimal", str(value)]
    if isinstance(value, float):
        return ["float", value.hex()]
    if isinstance(value, bytes | bytearray | memoryview):
        return ["bytes", bytes(value).hex()]
    if isinstance(value, datetime):
        # The read and the write connection may use different time zones.
        if value.tzinfo is not None:
            return ["timestamptz", value.astimezone(UTC).isoformat()]
        return ["timestamp", value.isoformat()]
    if isinstance(value, date | time):
        return [type(value).__name__, value.isoformat()]
    if isinstance(value, timedelta):
        return ["interval", [value.days, value.seconds, value.microseconds]]
    if isinstance(value, TEXT_FORM_TYPES):
        return [type(value).__name__, str(value)]
    if isinstance(value, list | tuple):
        return ["list", [_tagged(item) for item in value]]
    raise GuardRejected(f"primary keys of type {type(value).__name__} are not supported in writes")
