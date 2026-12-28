"""Turn a checked pipeline into what pymongo sends."""

from collections.abc import Mapping
from typing import Any

from bson import Decimal128, Int64, ObjectId

from dbsay.guard.mongo_values import is_wrapped, unwrap


def decode(value: Any) -> Any:  # noqa: ANN401  (any JSON)
    """Replace `{"$date": ...}` and the like by values.

    Only the forms the guard knows, by the guard's own test. bson.json_util reads more of them,
    among them one for JavaScript.
    """
    if is_wrapped(value):
        name, inner = next(iter(value.items()))
        found = unwrap(name, inner)
        match name:
            case "$oid":
                return ObjectId(str(found))
            case "$numberDecimal":
                return Decimal128(str(found))
            case "$numberLong":
                return Int64(str(found))
        return found
    if isinstance(value, Mapping):
        return {name: decode(inner) for name, inner in value.items()}
    if isinstance(value, list):
        return [decode(item) for item in value]
    return value
