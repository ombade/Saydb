"""Rules for changing documents (LLD 22.5): update_many, delete_many and insert_many.

A change is JSON like a pipeline, with the method in place of `pipeline`:

    {"collection": "orders", "update_many": {"filter": {...}, "update": {"$set": {...}}}}
    {"collection": "orders", "delete_many": {"filter": {...}}}
    {"collection": "orders", "insert_many": {"documents": [...]}}

MongoDB stores whatever it is given: a misspelled field becomes a new one, and text goes into a
field of dates. So fields and types have to be the ones the collection already has.
"""

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from dbsay.guard.models import GUARD_TOKEN, GuardContext, GuardedQuery, Rejected
from dbsay.guard.mongo_expressions import (
    MAX_LIST,
    Scope,
    arguments,
    as_object,
    conditions,
    field_at,
    new_name,
)
from dbsay.guard.mongo_guard import MAX_BYTES, check_pipeline, known_collection, write_out
from dbsay.guard.mongo_shape import NUMBERS, UNKNOWN, Shape
from dbsay.guard.mongo_values import Json, is_wrapped, literal_type, parse
from dbsay.models import TableRef

Kind = Literal["insert", "update", "delete"]
KINDS: Mapping[str, Kind] = {
    "update_many": "update",
    "delete_many": "delete",
    "insert_many": "insert",
}
UPDATES = ("$set", "$unset", "$inc", "$mul")
PLAIN_NUMBERS = NUMBERS - {"decimal"}


@dataclass(frozen=True)
class MongoWrite:
    """A checked change, still as JSON. `filter` is empty only for an insert."""

    kind: Kind
    target: TableRef
    filter: Mapping[str, Any] = field(default_factory=dict)
    update: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    documents: tuple[Mapping[str, Any], ...] = ()


def check_query(text: str, context: GuardContext, version: str) -> GuardedQuery:
    """Check a pipeline or a change. Raises Rejected."""
    query = as_object(parse(text, MAX_BYTES), "the query")
    if KINDS.keys().isdisjoint(query):
        return check_pipeline(query, context, version)
    if context.mode == "read_only":
        raise Rejected("hidden_write", "it changes documents, and here questions can only read")
    if len(query.keys() - {"collection"}) > 1:
        raise Rejected("write", "a query is one pipeline or one change, not several together")
    method = next(name for name in query if name in KINDS)
    arguments(query, "the query", ("collection", method), ("collection", method))
    target, shape = known_collection(query["collection"], context)
    if not context.primary_keys.get(target):
        raise Rejected("write", f"{target.name} is a view or keeps no ids, so it can't be changed")
    change = _CHECKS[method](query[method], shape)
    return GuardedQuery(
        sql=write_out({"collection": target.name, method: change}),
        kind="write",
        tables=frozenset({target}),
        default_schema=context.default_schema,
        guard_version=version,
        token=GUARD_TOKEN,
        language="mongo_pipeline",
        dialect="mongodb",
    )


def parse_change(guarded: GuardedQuery) -> MongoWrite:
    """Read a change back that the guard wrote out."""
    query = json.loads(guarded.sql)
    method = next(name for name in query if name in KINDS)
    given = query[method]
    return MongoWrite(
        kind=KINDS[method],
        target=TableRef(schema=guarded.default_schema, name=query["collection"]),
        filter=given.get("filter", {}),
        update=given.get("update", {}),
        documents=tuple(given.get("documents", ())),
    )


def _update_many(given: Json, root: Shape) -> Json:
    checked = arguments(given, "update_many", ("filter", "update"), ("filter", "update"))
    _filter(checked["filter"], root)
    update = as_object(checked["update"], "update")
    if not update:
        raise Rejected("write", "the update changes nothing")
    written: dict[str, dict[str, Any]] = {}
    for name, changes in update.items():
        if name not in UPDATES:
            raise Rejected(
                "operator",
                f"{name[:60]} isn't allowed in an update; the changes are {', '.join(UPDATES)},"
                ' as in {"$set": {"status": "paid"}}',
            )
        if not as_object(changes, name):
            raise Rejected("write", f"{name} changes nothing")
        written[name] = {path: _change(name, path, value, root) for path, value in changes.items()}
    _check_overlap([path for changes in written.values() for path in changes])
    return {"filter": checked["filter"], "update": written}


def _delete_many(given: Json, root: Shape) -> Json:
    checked = arguments(given, "delete_many", ("filter",), ("filter",))
    _filter(checked["filter"], root)
    return checked


def _insert_many(given: Json, root: Shape) -> Json:
    checked = arguments(given, "insert_many", ("documents",), ("documents",))
    documents = checked["documents"]
    if not isinstance(documents, list) or not 1 <= len(documents) <= MAX_LIST:
        raise Rejected("write", f"insert_many takes a list of 1 to {MAX_LIST} documents")
    id_types = root.fields["_id"].types if "_id" in root.fields else frozenset()
    for document in documents:
        if not as_object(document, "a document"):
            raise Rejected("write", "a document has no fields")
        if "_id" not in document and id_types and "objectId" not in id_types:
            raise Rejected(
                "write",
                "give each document an _id: here they are"
                f" {' or '.join(sorted(id_types))}, and MongoDB would make up an ObjectId",
            )
        _check_stored("", document, root, root)
    return checked


_CHECKS = {
    "update_many": _update_many,
    "delete_many": _delete_many,
    "insert_many": _insert_many,
}


def _filter(given: Json, root: Shape) -> None:
    if not as_object(given, "filter"):
        raise Rejected("write", "the filter is empty, so it would change every document")
    conditions(given, Scope(root))
    if any(text.startswith("$$NOW") for text in _texts(given)):
        # It is a new time in every statement, so the write could pick other documents than the
        # comparison just before it.
        raise Rejected("write", "$$NOW isn't allowed in a change; write the date out")


def _texts(value: Json) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict | list):
        for inner in value.values() if isinstance(value, dict) else value:
            yield from _texts(inner)


def _change(operator: str, path: str, value: Json, root: Shape) -> Json:
    """Check one change of a field, and return the value to write out."""
    found = field_at(root, path)
    if path.split(".")[0] == "_id":
        raise Rejected("write", "_id can't be changed; it says which document this is")
    if root.goes_through_array(path):
        raise Rejected("write", f"{path} is inside an array, and those can't be changed here")
    if operator == "$unset":
        return ""  # the server ignores the value
    if operator in ("$inc", "$mul"):
        kind = literal_type(value)
        if kind not in NUMBERS:
            raise Rejected("value", f"{operator} takes a number")
        _check_type(path, found, kind)
    elif isinstance(value, dict) and not is_wrapped(value):
        raise Rejected(
            "write",
            f"this would replace all of {path} and drop the fields that aren't named;"
            f' set them one by one, as in "{path}.name"',
        )
    else:
        _check_stored(path, value, found, root)
    return value


def _check_overlap(paths: list[str]) -> None:
    for path in paths:
        if any(f"{path}.".startswith(f"{other}.") for other in paths if other != path):
            raise Rejected("write", f"{path} is changed together with the object it is in")
    if len(set(paths)) < len(paths):
        raise Rejected("write", "a field is changed twice")


def _check_stored(path: str, value: Json, shape: Shape, root: Shape) -> None:
    """Check a value to store against what the field holds in other documents."""
    if isinstance(value, list):
        _check_type(path, shape, "array")
        for item in value:
            _check_stored(path, item, shape.element or UNKNOWN, root)
    elif isinstance(value, dict) and not is_wrapped(value):
        _check_type(path, shape, "object")
        for name, inner in value.items():
            whole = f"{path}.{new_name(name)}" if path else new_name(name)
            known = shape.fields.get(name) or (UNKNOWN if shape.is_open else None)
            # field_at names the fields that come close. None would only be left for a field that
            # exists through an array here, and then the document has the wrong form.
            if known is None:
                field_at(root, whole)
                raise Rejected("column", f"{whole} isn't a field in that place")
            _check_stored(whole, inner, known, root)
    else:
        _check_type(path, shape, literal_type(value))


def _check_type(path: str, shape: Shape, given: str) -> None:
    held = shape.types - {"null"}
    if not held or given == "null" or given in held:
        return
    # 5 and 5.5 mix in one field all the time. A plain number in a field of decimals would not be
    # exact.
    if given in PLAIN_NUMBERS and held & PLAIN_NUMBERS:
        return
    how = ""
    if "date" in held:
        how = '; write a date as {"$date": "2026-01-31T00:00:00Z"}'
    elif "objectId" in held:
        how = '; write an ObjectId as {"$oid": "<24 hexadecimal digits>"}'
    elif "decimal" in held:
        how = '; write a decimal as {"$numberDecimal": "12.50"}'
    raise Rejected("type", f"{path} holds {' or '.join(sorted(held))}, and this is {given}{how}")
