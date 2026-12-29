"""The JSON a pipeline is written in, and the few values JSON itself can't say.

A date is `{"$date": "2026-01-31T00:00:00Z"}` and an ObjectId `{"$oid": "..."}`, as in MongoDB's
own Extended JSON. Only four of its forms are known here. The adapter turns exactly these into
values and nothing else, so it can't read a form that the guard let through as plain data.
"""

import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from dbsay.guard.models import Rejected

Json = Any  # what json.loads gives; every part is checked before it is used
OBJECT_ID = re.compile(r"[0-9a-fA-F]{24}")
LARGEST_INTEGER = 2**63 - 1
WRAPPERS = {
    "$date": "date",
    "$oid": "objectId",
    "$numberDecimal": "decimal",
    "$numberLong": "long",
}


def parse(text: str, max_bytes: int) -> Json:
    """Read JSON strictly. Raises Rejected, also for a key given twice."""
    try:
        if len(text.encode()) > max_bytes:
            raise Rejected("size", f"the query is over {max_bytes // 1024} KB")
        found = json.loads(text, object_pairs_hook=_object, parse_constant=_no_constant)
        json.dumps(found, ensure_ascii=False).encode()  # JSON can spell half a character
    except json.JSONDecodeError as error:
        raise Rejected("parse", f"the query isn't valid JSON: {error}") from error
    except UnicodeEncodeError as error:
        raise Rejected("parse", "the query has a broken Unicode character") from error
    return found


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found = dict(pairs)
    if len(found) != len(pairs):
        names = [name for name, _ in pairs]
        twice = next(name for name in names if names.count(name) > 1)
        raise Rejected("parse", f"the key {twice[:60]!r} is given twice in one object")
    return found


def _no_constant(name: str) -> None:
    raise Rejected("parse", f"{name} isn't valid JSON")


def is_wrapped(value: object) -> bool:
    return isinstance(value, Mapping) and len(value) == 1 and next(iter(value)) in WRAPPERS


def literal_type(value: object) -> str:
    """The MongoDB type of a scalar. Raises Rejected if it isn't one, or is written wrong."""
    match value:
        case None:
            return "null"
        case bool():
            return "bool"
        case int():
            if abs(value) > LARGEST_INTEGER:
                raise Rejected("value", "a number is too large for MongoDB")
            return "int"
        case float():
            return "double"
        case str():
            return "string"
    if is_wrapped(value):
        name, inner = next(iter(value.items()))  # type: ignore[attr-defined]
        try:
            unwrap(name, inner)
        except (ValueError, TypeError, InvalidOperation) as error:
            raise Rejected("value", _HOW_TO_WRITE[name]) from error
        return WRAPPERS[name]
    raise Rejected("value", "expected a plain value here: text, a number, true, false or null")


_HOW_TO_WRITE = {
    "$date": 'write a date as {"$date": "2026-01-31T00:00:00Z"}',
    "$oid": 'write an ObjectId as {"$oid": "<24 hexadecimal digits>"}',
    "$numberDecimal": 'write a decimal as {"$numberDecimal": "12.50"}',
    "$numberLong": 'write a long as {"$numberLong": "12"}',
}


def unwrap(name: str, value: object) -> datetime | str | Decimal | int:
    """The value of `{name: value}`. An ObjectId stays text: its class comes with pymongo.

    Raises ValueError, TypeError or InvalidOperation.
    """
    if not isinstance(value, str):
        raise TypeError(name)
    if name == "$date":
        moment = datetime.fromisoformat(value)
        return moment if moment.tzinfo else moment.replace(tzinfo=UTC)
    if name == "$oid":
        if not OBJECT_ID.fullmatch(value):
            raise ValueError(name)
        return value
    if name == "$numberDecimal":
        number = Decimal(value)
        if not number.is_finite():
            raise ValueError(name)
        return number
    whole = int(value)
    if abs(whole) > LARGEST_INTEGER:
        raise ValueError(name)
    return whole
