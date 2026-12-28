"""Work out the fields of a collection from a sample of its documents (PRD 11.1, LLD 22).

Only names, types and counts leave this module. The values are looked at to learn their type and
then dropped, whether they are personal or not.

A path names a field: `address.city` is a field of a sub-document, `items[]` is an element of the
array `items`, and `items[].product_id` is a field of those elements.
"""

import logging
import re
import uuid
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from bson import (
    Binary,
    Code,
    DatetimeMS,
    DBRef,
    Decimal128,
    Int64,
    MaxKey,
    MinKey,
    ObjectId,
    Regex,
    Timestamp,
)

logger = logging.getLogger(__name__)

MAX_DEPTH = 8
# A document used as a dictionary ({"2024-01-01": 3, "2024-01-02": 5, ...}) makes a new path for
# every key. Past this many the rarest go: nobody can ask about them by name anyway.
MAX_PATHS = 500

NULL = "null"
SEPARATOR = " | "
# In order, because bool is an int in Python and Int64 is one too. Names are those of $type.
TYPES: tuple[tuple[type | tuple[type, ...], str], ...] = (
    (bool, "bool"),
    (Int64, "long"),
    (int, "int"),
    (float, "double"),
    (Code, "javascript"),  # before str, which it extends
    (str, "string"),
    ((datetime, DatetimeMS), "date"),
    (ObjectId, "objectId"),
    (Decimal128, "decimal"),
    (DBRef, "dbRef"),  # $type says object, but it is a reference and is worth telling apart
    ((bytes, Binary, uuid.UUID), "binData"),
    (Timestamp, "timestamp"),
    ((Regex, re.Pattern), "regex"),
    (MinKey, "minKey"),
    (MaxKey, "maxKey"),
    (Mapping, "object"),
    (list, "array"),
)


@dataclass(frozen=True)
class FieldInfo:
    """One path. `documents` and `types` count the sampled documents that have it, not values.

    `required` and `comment` come from a validator; a sample can't show that a field is always
    there.
    """

    documents: int
    types: Mapping[str, int]
    required: bool = False
    comment: str | None = None

    @property
    def type_name(self) -> str:
        """The types in one text, like `date | string`. Null is only named if there is no other."""
        names = sorted(name for name in self.types if name != NULL)
        return SEPARATOR.join(names) or NULL


@dataclass(frozen=True)
class FieldMap:
    """The fields of a collection, sorted by path with `_id` first, so parents come first.

    Not in the order they were seen: another random sample would give another order, and with it
    another structural hash.
    """

    documents: int
    fields: Mapping[str, FieldInfo]

    def presence(self, path: str) -> float | None:
        """The share of sampled documents with the path, or None for an empty collection."""
        return self.fields[path].documents / self.documents if self.documents else None


def infer_fields(documents: Iterable[Mapping[str, Any]]) -> FieldMap:
    """Read the documents once and count the types at every path."""
    total = 0
    present: Counter[str] = Counter()
    types: defaultdict[str, Counter[str]] = defaultdict(Counter)
    for document in documents:
        total += 1
        found = dict.fromkeys(_walk(document, "", 1))
        present.update(list(dict.fromkeys(path for path, _ in found)))
        for path, name in found:
            types[path][name] += 1
    kept = _most_common(present)
    if len(kept) < len(present):
        logger.warning(
            "too many different fields, the rarest are left out",
            extra={"paths": len(present), "kept": len(kept)},
        )
    return _sorted(total, {path: FieldInfo(present[path], dict(types[path])) for path in kept})


def _sorted(documents: int, fields: Mapping[str, FieldInfo]) -> FieldMap:
    order = sorted(fields, key=lambda path: (path != "_id", path))
    return FieldMap(documents, {path: fields[path] for path in order})


def _most_common(present: Counter[str]) -> list[str]:
    """The paths to keep, in their own order. A parent is as common as its fields, so it stays."""
    if len(present) <= MAX_PATHS:
        return list(present)
    # By name when equally common: that puts a parent before its fields, whatever came first.
    ranked = sorted(present, key=lambda path: (-present[path], path))[:MAX_PATHS]
    wanted = set(ranked)
    return [path for path in present if path in wanted]


def _walk(document: Mapping[str, Any], prefix: str, depth: int) -> Iterator[tuple[str, str]]:
    for name, value in document.items():
        if is_addressable(name):
            yield from _value(f"{prefix}{name}", value, depth)


def _value(path: str, value: object, depth: int) -> Iterator[tuple[str, str]]:
    kind = type_of(value)
    yield path, kind
    if depth >= MAX_DEPTH:
        return
    if kind == "object" and isinstance(value, Mapping):
        yield from _walk(value, f"{path}.", depth + 1)
    elif isinstance(value, list):
        for element in value:
            yield from _value(f"{path}[]", element, depth + 1)


def is_addressable(name: str) -> bool:
    """A pipeline can't name a field with a dot or a leading dollar, and brackets are ours."""
    return bool(name) and not name.startswith("$") and not set(name) & {".", "[", "]", "\0"}


def type_of(value: object) -> str:
    if value is None:
        return NULL
    return next((name for kind, name in TYPES if isinstance(value, kind)), "unknown")


# Validators


def with_validator(found: FieldMap, schema: Mapping[str, Any]) -> FieldMap:
    """Let a collection's $jsonSchema decide the types of the fields it describes.

    The sample still says how often each one is there, and adds the fields the schema leaves out.
    A field that only the schema has gets a count of zero.
    """
    fields = dict(found.fields)
    for path, name, required, comment in _schema_fields(schema, "", True, 1):
        seen = fields.get(path)
        documents = seen.documents if seen else 0
        types: Mapping[str, int] = dict.fromkeys(name, documents) or (seen.types if seen else {})
        fields[path] = FieldInfo(documents, types, required, comment)
    return _sorted(found.documents, fields)


SchemaField = tuple[str, tuple[str, ...], bool, str | None]


def _schema_fields(
    schema: Mapping[str, Any], prefix: str, always: bool, depth: int
) -> Iterator[SchemaField]:
    """`always` is False below a field that may be missing: its own fields may be missing too."""
    required = schema.get("required", ())
    for name, rules in schema.get("properties", {}).items():
        if is_addressable(name) and isinstance(rules, Mapping):
            yield from _rules(f"{prefix}{name}", rules, always and name in required, depth)


def _rules(
    path: str, rules: Mapping[str, Any], required: bool, depth: int
) -> Iterator[SchemaField]:
    names = _bson_types(rules)
    comment = rules.get("description")
    yield (
        path,
        names,
        required and bool(names) and NULL not in names,
        comment if isinstance(comment, str) else None,
    )
    if depth >= MAX_DEPTH:
        return
    yield from _schema_fields(rules, f"{path}.", required, depth + 1)
    items = rules.get("items")
    if isinstance(items, Mapping):  # an array may be empty, so nothing in it is required
        yield from _rules(f"{path}[]", items, False, depth + 1)


JSON_TYPES = {"boolean": "bool", "number": "number", "integer": "int"}


def _bson_types(rules: Mapping[str, Any]) -> tuple[str, ...]:
    """`bsonType` has MongoDB's names, `type` those of JSON Schema. Both can be a list."""
    given = rules.get("bsonType", rules.get("type", ()))
    names = (given,) if isinstance(given, str) else tuple(given)
    if "bsonType" not in rules:
        names = tuple(JSON_TYPES.get(name, name) for name in names)
    return names
