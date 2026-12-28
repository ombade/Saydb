"""The guard for MongoDB pipelines (LLD 22, PRD 11.1).

A query is JSON: `{"collection": "orders", "pipeline": [...]}`; mongo_writes.py has changes.
Every stage, operator, collection and field in it has to be known, in sub-pipelines too. Anything
else is refused.
"""

import json
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

from dbsay.guard.models import GUARD_TOKEN, GuardContext, GuardedQuery, Rejected
from dbsay.guard.mongo_expressions import (
    MAX_LIST,
    Scope,
    arguments,
    as_object,
    conditions,
    expression,
    field_at,
    fits,
    new_name,
    refused_operator,
    variables,
)
from dbsay.guard.mongo_operators import (
    ACCUMULATOR_ARGUMENTS,
    ACCUMULATORS,
    ADDING,
    ORDERED,
    RANKS,
    WINDOW,
    WRITING,
)
from dbsay.guard.mongo_shape import (
    UNKNOWN,
    Shape,
    array_of,
    change,
    document,
    fresh,
    merged,
    only,
    repeated,
    shape_of,
    typed,
    without,
)
from dbsay.guard.mongo_values import Json, is_wrapped, literal_type
from dbsay.models import TableRef

MAX_BYTES = 20 * 1024
MAX_STAGES = 50  # in the whole query
MAX_NESTING = 3  # pipelines inside pipelines
MAX_PATHS = 500  # as many as inference keeps; a collection at the limit may have more
UNITS = {"year", "quarter", "month", "week", "day", "hour", "minute", "second", "millisecond"}

Stage = tuple[Json, Shape]  # the stage as it will run, and the documents it gives


def check_pipeline(given: Json, context: GuardContext, version: str) -> GuardedQuery:
    """Raises Rejected. The query in the result is written out again from what was checked."""
    names = ("collection", "pipeline")
    query = arguments(given, "the query", names, names)
    walker = _Walker(context)
    source = walker.collection(query["collection"])
    pipeline, _ = walker.pipeline(query["pipeline"], Scope(walker.shape(source)))
    return GuardedQuery(
        sql=write_out({"collection": source.name, "pipeline": _capped(pipeline, context)}),
        kind="read",
        tables=frozenset(walker.tables),
        default_schema=context.default_schema,
        guard_version=version,
        token=GUARD_TOKEN,
        language="mongo_pipeline",
        dialect="mongodb",
    )


def known_collection(name: object, context: GuardContext) -> tuple[TableRef, Shape]:
    """The collection and its documents. Raises Rejected if the caller may not use it."""
    walker = _Walker(context)
    found = walker.collection(name)
    return found, walker.shape(found)


def write_out(query: Mapping[str, Any]) -> str:
    """Keeps the order of keys: $sort reads it."""
    return json.dumps(query, ensure_ascii=False, allow_nan=False, separators=(", ", ": "))


class _Walker:
    def __init__(self, context: GuardContext) -> None:
        self._context = context
        self._stages = 0
        self._nesting = 0
        self.tables: set[TableRef] = set()
        self._checks: dict[str, Callable[[Json, Scope], Stage]] = {
            "$match": self._match,
            "$project": self._project,
            "$addFields": self._add_fields,
            "$set": self._add_fields,
            "$unset": self._unset,
            "$group": self._group,
            "$sort": self._sort,
            "$limit": self._limit,
            "$skip": self._skip,
            "$unwind": self._unwind,
            "$lookup": self._lookup,
            "$unionWith": self._union,
            "$facet": self._facet,
            "$count": self._count,
            "$bucket": self._bucket,
            "$bucketAuto": self._bucket_auto,
            "$sortByCount": self._sort_by_count,
            "$setWindowFields": self._window,
            "$replaceRoot": self._replace_root,
            "$replaceWith": self._replace_with,
        }

    # Collections

    def collection(self, name: object) -> TableRef:
        """The same message for a missing and a forbidden one, as for tables."""
        if not isinstance(name, str):
            raise Rejected("table", "the name of a collection has to be text")
        schema = self._context.default_schema
        for plain in (name, name.removeprefix(f"{schema}.")):
            found = TableRef(schema=schema, name=plain) if plain else None
            if found and not plain.startswith("system.") and self._context.permits(found):
                self.tables.add(found)
                return found
        raise Rejected("table", f"unknown collection, or not permitted: {name[:100]}")

    def shape(self, table: TableRef) -> Shape:
        columns = self._context.tables[table]
        facts = self._context.key_facts.tables.get(table) if self._context.key_facts else None
        keys = facts.keys if facts else ()
        shape = shape_of(columns, [next(iter(key)) for key in keys if len(key) == 1])
        return replace(shape, is_open=shape.is_open or len(columns) >= MAX_PATHS)

    # Pipelines

    def pipeline(self, stages: object, scope: Scope) -> tuple[list[dict[str, Any]], Shape]:
        if not isinstance(stages, list):
            raise Rejected("parse", "a pipeline has to be a list of stages")
        checked = []
        for number, stage in enumerate(stages, start=1):
            self._stages += 1
            if self._stages > MAX_STAGES:
                raise Rejected("size", f"the query has more than {MAX_STAGES} stages")
            name, given = _only_item(stage, number)
            try:
                written, shape = self._stage(name, given, scope)
            except Rejected as rejected:
                where = f"stage {number} ({name[:40]}): "
                raise Rejected(rejected.rule, where + rejected.reason) from None
            scope = replace(scope, root=shape)
            checked.append({name: written})
        return checked, scope.root

    def _stage(self, name: str, given: object, scope: Scope) -> Stage:
        check = self._checks.get(name)
        if check is not None:
            return check(given, scope)
        if name in WRITING:
            raise Rejected("stage", "it writes to a collection, and questions can only read")
        raise Rejected("stage", f"not allowed; the stages are {', '.join(self._checks)}")

    def _inner(self, stages: object, scope: Scope) -> tuple[list[dict[str, Any]], Shape]:
        self._nesting += 1
        if self._nesting > MAX_NESTING:
            raise Rejected("size", f"pipelines can be nested {MAX_NESTING} deep")
        found = self.pipeline(stages, scope)
        self._nesting -= 1
        return found

    # Stages that keep the documents

    def _match(self, given: Json, scope: Scope) -> Stage:
        conditions(given, scope)
        return given, scope.root

    def _sort(self, given: Json, scope: Scope) -> Stage:
        _sort_order(given, scope)
        return given, scope.root

    def _limit(self, given: Json, scope: Scope) -> Stage:
        return _whole(given, 1), scope.root

    def _skip(self, given: Json, scope: Scope) -> Stage:
        return _whole(given, 0), scope.root

    # Stages that change fields

    def _project(self, given: Json, scope: Scope) -> Stage:
        entries = _flat(as_object(given, "$project"))
        if not entries:
            raise Rejected("parse", "$project needs at least one field")
        for path, value in entries.items():
            if _is_switch(value):
                field_at(scope.root, path)
        switched = {path for path, value in entries.items() if _is_switch(value) and path != "_id"}
        dropped = {path for path in switched if not entries[path]}
        keeps_id = not _is_switch(entries.get("_id")) or bool(entries.get("_id"))
        if dropped:
            if dropped != switched or len(entries) > len(switched) + ("_id" in entries):
                raise Rejected("parse", "$project either keeps fields or drops them, not both")
            shape = scope.root
            for path in [*dropped, *([] if keeps_id else ["_id"])]:
                shape = without(shape, path)
            return given, shape
        if set(entries) == {"_id"} and not keeps_id:
            return given, without(scope.root, "_id")
        kept = [*switched, *(["_id"] if keeps_id and scope.root.at("_id") else [])]
        shape = only(scope.root, kept)
        return given, _with_computed(shape, entries, scope)

    def _add_fields(self, given: Json, scope: Scope) -> Stage:
        entries = _flat(as_object(given, "$addFields"))
        if not entries:
            raise Rejected("parse", "it needs at least one field")
        return given, _with_computed(scope.root, entries, scope, literals=True)

    def _unset(self, given: Json, scope: Scope) -> Stage:
        shape = scope.root
        for path in given if isinstance(given, list) else [given]:
            field_at(shape, path)
            shape = without(shape, path)
        return given, shape

    def _replace_root(self, given: Json, scope: Scope) -> Stage:
        checked = arguments(given, "$replaceRoot", ("newRoot",), ("newRoot",))
        return given, self._replace_with(checked["newRoot"], scope)[1]

    def _replace_with(self, given: Json, scope: Scope) -> Stage:
        shape = expression(given, scope)
        if shape.is_array or (shape.types and "object" not in shape.types):
            raise Rejected("value", "the new document has to be an object; $unwind an array first")
        return given, shape

    # Stages that make new documents

    def _group(self, given: Json, scope: Scope) -> Stage:
        if "_id" not in as_object(given, "$group"):
            raise Rejected("parse", "$group needs an _id: what to group by, or null for everything")
        key = expression(given["_id"], scope)
        outputs = {name: value for name, value in given.items() if name != "_id"}
        fields = _outputs(outputs, scope, ACCUMULATORS)
        identity = replace(fresh(key), unique=True)
        return given, document({"_id": identity, **fields})

    def _count(self, given: Json, scope: Scope) -> Stage:
        return given, document({new_name(given): typed("int")})

    def _sort_by_count(self, given: Json, scope: Scope) -> Stage:
        key = fresh(expression(given, scope))
        return given, document({"_id": replace(key, unique=True), "count": typed("int")})

    def _bucket(self, given: Json, scope: Scope) -> Stage:
        checked = arguments(
            given,
            "$bucket",
            ("groupBy", "boundaries", "default", "output"),
            ("groupBy", "boundaries"),
        )
        limits = checked["boundaries"]
        if not isinstance(limits, list) or not 2 <= len(limits) <= MAX_LIST:
            raise Rejected("value", "boundaries is a list of at least two values")
        for limit in [*limits, checked.get("default")]:
            literal_type(limit)
        expression(checked["groupBy"], scope)
        return given, _buckets(checked, typed(literal_type(limits[0])), scope)

    def _bucket_auto(self, given: Json, scope: Scope) -> Stage:
        checked = arguments(
            given, "$bucketAuto", ("groupBy", "buckets", "output"), ("groupBy", "buckets")
        )
        _whole(checked["buckets"], 1)
        key = fresh(expression(checked["groupBy"], scope))
        return given, _buckets(checked, document({"min": key, "max": key}), scope)

    def _window(self, given: Json, scope: Scope) -> Stage:
        checked = arguments(
            given, "$setWindowFields", ("partitionBy", "sortBy", "output"), ("output",)
        )
        if "partitionBy" in checked:
            expression(checked["partitionBy"], scope)
        if "sortBy" in checked:
            _sort_order(checked["sortBy"], scope)
        shape = scope.root
        for path, value in as_object(checked["output"], "output").items():
            operators = dict(as_object(value, "a window field"))
            _window_bounds(operators.pop("window", None))
            _needs_order(operators, checked.get("sortBy", {}))
            found = _accumulated(operators, scope, WINDOW)
            shape = change(shape, _new_path(path), lambda _, found=found: found)  # type: ignore[misc]
        return given, shape

    # Arrays and other collections

    def _unwind(self, given: Json, scope: Scope) -> Stage:
        options = given if isinstance(given, dict) else {"path": given}
        names = ("path", "includeArrayIndex", "preserveNullAndEmptyArrays")
        checked = arguments(options, "$unwind", names, ("path",))
        path = checked["path"]
        if not isinstance(path, str) or not path.startswith("$") or path.startswith("$$"):
            raise Rejected("value", 'write the path with a dollar sign, as in "$items"')
        if not isinstance(checked.get("preserveNullAndEmptyArrays", False), bool):
            raise Rejected("value", "preserveNullAndEmptyArrays is true or false")
        path = path[1:]
        found = field_at(scope.root, path)
        if scope.root.goes_through_array(path):
            raise Rejected("value", f"{path} is inside an array; $unwind that one first")
        if found.types and not found.is_array:
            raise Rejected("value", f"{path} isn't an array")
        shape = scope.root
        if not found.at_most_one:
            shape = self._several(shape, path, f"$unwind of {path} gives one document per element")
        element = found.element or UNKNOWN
        shape = change(shape, path, lambda _: element)
        if "includeArrayIndex" in checked:
            index = _new_path(checked["includeArrayIndex"])
            shape = change(shape, index, lambda _: typed("long"))
        return given, shape

    def _several(self, shape: Shape, path: str, reason: str) -> Shape:
        """Mark everything outside the path as coming back in several documents."""
        if self._context.key_facts is None:
            return shape
        name, _, rest = path.partition(".")
        fields = {
            other: self._several(inner, rest, reason)
            if other == name and rest
            else inner
            if other == name
            else repeated(inner, reason)
            for other, inner in shape.fields.items()
        }
        return replace(shape, fields=fields, repeated=shape.repeated or reason, unique=False)

    def _lookup(self, given: Json, scope: Scope) -> Stage:
        checked = arguments(
            given,
            "$lookup",
            ("from", "localField", "foreignField", "let", "pipeline", "as"),
            ("from", "as"),
        )
        by_field = "localField" in checked or "foreignField" in checked
        if not by_field and "pipeline" not in checked:
            raise Rejected("parse", "$lookup needs localField and foreignField, or a pipeline")
        source = self.collection(checked["from"])
        foreign = self.shape(source)
        written = {**checked, "from": source.name}
        at_most_one, reason = False, None
        if by_field:
            arguments(checked, "$lookup", checked, ("localField", "foreignField"))
            local = field_at(scope.root, checked["localField"])
            other = field_at(foreign, checked["foreignField"])
            _same_type(checked, local, other)
            in_array = local.is_array or scope.root.goes_through_array(checked["localField"])
            at_most_one = other.unique and not in_array
            if self._context.key_facts and not local.unique:
                reason = f"one document of {source.name} can belong to several here"
        if "pipeline" in checked:
            inner = Scope(foreign, variables(checked.get("let", {}), scope))
            written["pipeline"], foreign = self._inner(checked["pipeline"], inner)
        elif "let" in checked:
            raise Rejected("parse", "let is for a pipeline, and there is none")
        foreign = repeated(foreign, reason) if reason else foreign
        found = array_of(foreign, at_most_one=at_most_one)
        return written, change(scope.root, _new_path(checked["as"]), lambda _: found)

    def _union(self, given: Json, scope: Scope) -> Stage:
        options = given if isinstance(given, dict) else {"coll": given}
        checked = arguments(options, "$unionWith", ("coll", "pipeline"), ("coll",))
        source = self.collection(checked["coll"])
        written = {**checked, "coll": source.name}
        shape = self.shape(source)
        if "pipeline" in checked:
            written["pipeline"], shape = self._inner(checked["pipeline"], Scope(shape))
        # A value can now be in documents from both sides.
        return written, _not_unique(merged(scope.root, shape))

    def _facet(self, given: Json, scope: Scope) -> Stage:
        if not as_object(given, "$facet"):
            raise Rejected("parse", "$facet needs at least one pipeline")
        written, fields = {}, {}
        for name, stages in given.items():
            inner, shape = self._inner(stages, scope)
            # All of a facet's documents end up in one, so the limit at the end doesn't reach them.
            written[new_name(name)] = _capped(inner, self._context)
            fields[name] = array_of(shape)
        return written, document(fields)


def _capped(pipeline: list[dict[str, Any]], context: GuardContext) -> list[dict[str, Any]]:
    """End with a limit. A checked query comes out of a second check unchanged."""
    most = context.row_cap + 1
    last = pipeline[-1] if pipeline else {}
    return pipeline if last.get("$limit", most + 1) <= most else [*pipeline, {"$limit": most}]


def _only_item(stage: object, number: int) -> tuple[str, Any]:
    if not isinstance(stage, dict) or len(stage) != 1:
        raise Rejected("parse", f"stage {number} has to be an object with one key, its name")
    name, given = next(iter(stage.items()))
    return name, given


def _whole(value: Json, least: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not least <= value < 2**31:
        raise Rejected("value", f"expected a whole number from {least} up")
    return value


def _is_switch(value: object) -> bool:
    """`1`, `0`, true or false in $project: keep or drop the field."""
    return isinstance(value, int) and value in (0, 1)


def _flat(given: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    """`{"address": {"city": 1}}` means the same as `{"address.city": 1}`."""
    entries: dict[str, Any] = {}
    for name, value in given.items():
        path = _new_path(prefix + name)
        nested = isinstance(value, dict) and value and not is_wrapped(value)
        if nested and not any(key.startswith("$") for key in value):
            entries |= _flat(value, f"{path}.")
        else:
            entries[path] = value
    return entries


def _new_path(path: object) -> str:
    if not isinstance(path, str):
        raise Rejected("column", "the name of a field has to be text")
    for name in path.split("."):
        new_name(name)
    return path


def _with_computed(
    shape: Shape, entries: Mapping[str, Any], scope: Scope, *, literals: bool = False
) -> Shape:
    for path, value in entries.items():
        if literals or not _is_switch(value):
            found = expression(value, scope)
            shape = change(shape, path, lambda _, found=found: found)  # type: ignore[misc]
    return shape


def _sort_order(given: object, scope: Scope | None) -> None:
    order = as_object(given, "a sort order")
    if not order:
        raise Rejected("parse", "a sort order needs at least one field")
    for path, way in order.items():
        if way not in (1, -1) or isinstance(way, bool):
            raise Rejected("value", "sort by 1 (ascending) or -1 (descending)")
        if scope is not None:
            field_at(scope.root, path)


def _outputs(given: object, scope: Scope, allowed: frozenset[str]) -> dict[str, Shape]:
    return {
        new_name(name): fresh(_accumulated(as_object(value, f"the field {name}"), scope, allowed))
        for name, value in as_object(given, "output").items()
    }


def _buckets(checked: Mapping[str, Any], key: Shape, scope: Scope) -> Shape:
    default = {"count": typed("int")}
    fields = _outputs(checked["output"], scope, ACCUMULATORS) if "output" in checked else default
    return document({"_id": key, **fields})


def _accumulated(given: Mapping[str, Any], scope: Scope, allowed: frozenset[str]) -> Shape:
    if len(given) != 1:
        raise Rejected("parse", "each result needs exactly one operator, such as $sum")
    name, value = next(iter(given.items()))
    if name not in allowed:
        raise refused_operator(name, "a result of a group")
    if name == "$count" or name in RANKS:
        if value != {}:
            raise Rejected("value", f"{name} takes an empty object")
        return typed("int")
    options = ACCUMULATOR_ARGUMENTS.get(name)
    if options is None:
        found = expression(value, scope)
        if name in ADDING:
            _adds_once(name, value, found)
            return typed("double")
        return array_of(found) if name in ("$push", "$addToSet") else found
    checked = arguments(value, name, options)
    if "sortBy" in checked:
        _sort_order(checked["sortBy"], scope)
    _known_unit(checked)
    inputs = [
        expression(inner, scope)
        for key, inner in checked.items()
        if key in ("input", "output", "n", "p", "method", "default", "by", "N", "alpha")
    ]
    if name in ("$top", "$bottom"):
        return inputs[0] if len(inputs) == 1 else UNKNOWN
    return UNKNOWN


def _adds_once(name: str, value: object, found: Shape) -> None:
    """Refuse what gives a wrong number without an error."""
    if isinstance(value, str) and found.is_array and found.types == {"array"}:
        raise Rejected(
            "array",
            f"{name} skips arrays, so {value} would add nothing: $unwind the array first,"
            f' or add up each document\'s own with {{"{name}": {{"$sum": "{value}"}}}}',
        )
    if found.repeated:
        raise Rejected(
            "fan_out",
            f"{name} would count the same value several times, because {found.repeated}."
            " Group by the document's _id first and keep the value with $first,"
            " or add it up before that stage",
        )


def _needs_order(operators: Mapping[str, Any], order: Mapping[str, Any]) -> None:
    """The server refuses these too, but its error wouldn't reach the model."""
    for name in operators:
        if name in RANKS and len(order) != 1:
            raise Rejected("value", f"{name} needs a sortBy with exactly one field")
        if name in ORDERED and not order:
            raise Rejected("value", f"{name} needs a sortBy")


def _known_unit(options: Mapping[str, Any]) -> None:
    unit = options.get("unit", "day")
    if not isinstance(unit, str) or unit not in UNITS:
        raise Rejected("value", f"the units of time are {', '.join(sorted(UNITS))}")


def _window_bounds(given: object) -> None:
    if given is None:
        return
    checked = arguments(given, "window", ("documents", "range", "unit"))
    if len(checked.keys() & {"documents", "range"}) != 1:
        raise Rejected("parse", "a window has either documents or range")
    _known_unit(checked)
    bounds = checked.get("documents", checked.get("range"))
    ends = bounds if isinstance(bounds, list) else []
    if len(ends) != 2 or not all(
        end in ("current", "unbounded")
        or (isinstance(end, int | float) and not isinstance(end, bool))
        for end in ends
    ):
        raise Rejected(
            "value", 'a window goes from one end to another, as ["unbounded", "current"]'
        )


def _same_type(checked: Mapping[str, Any], local: Shape, foreign: Shape) -> None:
    left, right = local.element or local, foreign.element or foreign
    if not fits(left, right):
        raise Rejected(
            "type",
            f"{checked['localField']} holds {' or '.join(sorted(left.types))} and"
            f" {checked['foreignField']} holds {' or '.join(sorted(right.types))},"
            " so they never match",
        )


def _not_unique(shape: Shape) -> Shape:
    return replace(
        shape,
        fields={name: replace(inner, unique=False) for name, inner in shape.fields.items()},
    )
