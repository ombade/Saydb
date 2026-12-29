"""Check expressions and $match conditions, and work out what they give."""

import difflib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from dbsay.guard.models import Rejected
from dbsay.guard.mongo_operators import (
    ARGUMENTS,
    COMPARISONS,
    EXPRESSIONS,
    FIELD_COMPARISONS,
    FIELD_LISTS,
    JAVASCRIPT,
)
from dbsay.guard.mongo_shape import (
    KNOWN,
    NUMBERS,
    UNKNOWN,
    Shape,
    array_of,
    document,
    typed,
)
from dbsay.guard.mongo_values import Json, is_wrapped, literal_type

MAX_PATTERN = 500
MAX_LIST = 1_000


@dataclass(frozen=True)
class Scope:
    """The document an expression reads, and the variables it can use."""

    root: Shape
    variables: Mapping[str, Shape] = field(default_factory=dict)

    def having(self, variables: Mapping[str, Shape]) -> "Scope":
        return replace(self, variables={**self.variables, **variables})


# Names -------------------------------------------------------------------------------------------


def field_at(root: Shape, path: object) -> Shape:
    """The field a path names. Raises Rejected if there is no such field."""
    if not isinstance(path, str) or not path or "\0" in path:
        raise Rejected("column", "a field name has to be text")
    if any(not name or name.startswith("$") for name in path.split(".")):
        raise Rejected("column", f"{path[:100]!r} isn't a field path")
    found = root.at(path)
    if found is None:
        raise Rejected("column", _no_such_field(root, path))
    return found


def _no_such_field(root: Shape, path: str) -> str:
    names = list(_paths(root))
    close = difflib.get_close_matches(path, names, n=3, cutoff=0.6)
    last = path.rpartition(".")[2]
    close += [name for name in names if name.rpartition(".")[2] == last and name not in close]
    hint = f"; did you mean {', '.join(close[:3])}?" if close else ""
    return f"there is no field {path[:100]!r} at this point of the pipeline{hint}"


def _paths(shape: Shape, prefix: str = "") -> Iterable[str]:
    inner = shape.element if shape.element is not None else shape
    if inner is not shape:
        yield from _paths(inner, prefix)
        return
    for name, found in shape.fields.items():
        yield prefix + name
        yield from _paths(found, f"{prefix}{name}.")


def new_name(name: object) -> str:
    """A name the pipeline gives to a field. Dots would make it a path."""
    if (
        not isinstance(name, str)
        or not name
        or name.startswith("$")
        or "." in name
        or "\0" in name
        or len(name) > 100
    ):
        raise Rejected("column", f"{str(name)[:60]!r} can't be the name of a new field")
    return name


def as_object(value: object, what: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise Rejected("parse", f"{what} has to be an object")
    return value


def arguments(value: object, what: str, allowed: Iterable[str], needed: Iterable[str] = ()) -> Json:
    """An object with only these keys."""
    given = as_object(value, what)
    known = sorted(allowed)
    unknown = [name for name in given if name not in known]
    if unknown:
        raise Rejected(
            "parse", f"{what} has no option {unknown[0][:60]!r}; it takes {', '.join(known)}"
        )
    missing = [name for name in needed if name not in given]
    if missing:
        raise Rejected("parse", f"{what} needs {missing[0]!r}")
    return given


def refused_operator(name: str, where: str) -> Rejected:
    if name in JAVASCRIPT:
        return Rejected("operator", f"{name} runs JavaScript on the server and isn't allowed")
    return Rejected("operator", f"{name[:60]} isn't allowed in {where}")


# Expressions -------------------------------------------------------------------------------------


def expression(value: object, scope: Scope) -> Shape:
    """Check an expression and return the shape of its result."""
    if isinstance(value, str) and value.startswith("$"):
        return _reference(value, scope)
    if isinstance(value, list):
        return _combined([expression(item, scope) for item in value], _array)
    if isinstance(value, dict) and not is_wrapped(value):
        if any(name.startswith("$") for name in value):
            return _operator(value, scope)
        parts = {new_name(name): expression(inner, scope) for name, inner in value.items()}
        return _combined(list(parts.values()), lambda _: document(parts))
    return replace(typed(literal_type(value)), constant=True)


def _array(parts: list[Shape]) -> Shape:
    return array_of(parts[0] if len(parts) == 1 else UNKNOWN)


def _combined(parts: list[Shape], build: Callable[[list[Shape]], Shape]) -> Shape:
    return _made_from(parts, build(parts))


def _made_from(parts: list[Shape], result: Shape) -> Shape:
    """Repeated only if every field that went into it is."""
    fields = [part for part in parts if not part.constant]
    return replace(
        result,
        unique=False,
        constant=not fields,
        repeated=fields[0].repeated if fields and all(part.repeated for part in fields) else None,
    )


def _reference(text: str, scope: Scope) -> Shape:
    if not text.startswith("$$"):
        return _value_at(scope.root, text[1:])
    name, _, path = text[2:].partition(".")
    if name in scope.variables:
        found = scope.variables[name]
    elif name in ("ROOT", "CURRENT"):
        found = scope.root
    elif name == "NOW" and not path:
        return replace(typed("date"), constant=True)
    elif name == "REMOVE" and not path:
        return replace(UNKNOWN, constant=True)
    else:
        raise Rejected("operator", f"there is no variable $${name[:60]}")
    return _value_at(found, path) if path else found


def _value_at(root: Shape, path: str) -> Shape:
    """In an expression `$items.sku` gives a list with the sku of every item."""
    if any(name.isdigit() for name in path.split(".")):
        raise Rejected("column", "use $arrayElemAt to take one element of an array")
    found = field_at(root, path)
    if root.is_array or root.goes_through_array(path):
        return replace(array_of(found), repeated=found.repeated)
    return found


def _operator(value: dict[str, Any], scope: Scope) -> Shape:
    if len(value) != 1:
        raise Rejected("parse", "an operator has to be alone in its object")
    name, given = next(iter(value.items()))
    special = _SPECIAL.get(name)
    if special is not None:
        return special(given, scope)
    if name not in EXPRESSIONS:
        raise refused_operator(name, "an expression")
    named = ARGUMENTS.get(name)
    if named and isinstance(given, dict) and not any(key.startswith("$") for key in given):
        checked = arguments(given, name, named)
        if name == "$sortArray":
            checked = {"input": checked.get("input"), **_sort_key(checked)}
        parts = [expression(inner, scope) for inner in checked.values()]
    else:
        items = given if isinstance(given, list) else [given]
        parts = [expression(item, scope) for item in items]
    if name in COMPARISONS and len(parts) == 2:
        _comparable(name, *parts)
    return _made_from(parts, _result(EXPRESSIONS[name], parts))


def _sort_key(checked: Mapping[str, Any]) -> dict[str, Any]:
    """`sortBy` names fields of the elements, which may be made up on the way: only its form."""
    by = checked.get("sortBy")
    directions = list(by.values()) if isinstance(by, dict) else [by]
    if not directions or any(way not in (1, -1) or isinstance(way, bool) for way in directions):
        raise Rejected("value", "sort by 1 (ascending) or -1 (descending)")
    return {}


def _result(kind: str, parts: list[Shape]) -> Shape:
    first = parts[0] if parts else UNKNOWN
    if kind == "any":
        return UNKNOWN
    if kind == "same":
        return first
    if kind == "element":
        if len(parts) == 1 or first.is_array:
            return first.element or first
        return UNKNOWN
    return typed(kind)


def _literal(given: object, _: Scope) -> Shape:
    return replace(typed(literal_type(given)), constant=True)


def _condition(given: object, scope: Scope) -> Shape:
    names = ("if", "then", "else")
    if isinstance(given, list):
        if len(given) != len(names):
            raise Rejected("parse", "$cond takes a condition and two results")
        given = dict(zip(names, given, strict=True))
    checked = arguments(given, "$cond", names, names)
    expression(checked["if"], scope)
    return _either([expression(checked[name], scope) for name in ("then", "else")])


def _switch(given: object, scope: Scope) -> Shape:
    checked = arguments(given, "$switch", ("branches", "default"), ("branches",))
    if not isinstance(checked["branches"], list) or not checked["branches"]:
        raise Rejected("parse", "$switch needs a list of branches")
    results = []
    for branch in checked["branches"]:
        parts = arguments(branch, "a branch of $switch", ("case", "then"), ("case", "then"))
        expression(parts["case"], scope)
        results.append(expression(parts["then"], scope))
    if "default" in checked:
        results.append(expression(checked["default"], scope))
    return _either(results)


def _if_null(given: object, scope: Scope) -> Shape:
    if not isinstance(given, list) or len(given) < 2:
        raise Rejected("parse", "$ifNull takes a list: a value and what replaces it")
    return _either([expression(item, scope) for item in given])


def _either(parts: list[Shape]) -> Shape:
    """One of several results. Which one was decided elsewhere, so conditions don't count."""
    typeless = any(not part.types for part in parts)
    types = frozenset().union(*(part.types for part in parts)) - {"null"}
    objects = [part for part in parts if part.fields or part.is_array]
    if objects:
        result = replace(objects[0], is_open=True)
    else:
        result = UNKNOWN if typeless else typed(*types)
    return _made_from(parts, result)


def _filter(given: object, scope: Scope) -> Shape:
    checked = arguments(
        given, "$filter", ("input", "as", "cond", "limit", "arrayIndexAs"), ("input", "cond")
    )
    source, inner = _over_elements(checked, scope)
    expression(checked["cond"], inner)
    if "limit" in checked:
        expression(checked["limit"], scope)
    return source


def _map(given: object, scope: Scope) -> Shape:
    checked = arguments(given, "$map", ("input", "as", "in"), ("input", "in"))
    source, inner = _over_elements(checked, scope)
    return _made_from([source], array_of(expression(checked["in"], inner)))


def _over_elements(checked: Mapping[str, Any], scope: Scope) -> tuple[Shape, Scope]:
    source = expression(checked["input"], scope)
    if "arrayIndexAs" in checked:
        raise Rejected("operator", "arrayIndexAs needs a newer server than MongoDB 8.0")
    name = _variable(checked.get("as", "this"))
    return source, scope.having({name: source.element or UNKNOWN})


def _reduce(given: object, scope: Scope) -> Shape:
    names = ("input", "initialValue", "in")
    checked = arguments(given, "$reduce", names, names)
    source = expression(checked["input"], scope)
    start = expression(checked["initialValue"], scope)
    inner = scope.having(
        {"this": source.element or UNKNOWN, "value": replace(UNKNOWN, constant=True)}
    )
    expression(checked["in"], inner)
    simple = start.types and not start.is_array and not start.fields
    return _made_from([source], start if simple else UNKNOWN)


def _let(given: object, scope: Scope) -> Shape:
    checked = arguments(given, "$let", ("vars", "in"), ("vars", "in"))
    return expression(checked["in"], scope.having(variables(checked["vars"], scope)))


def variables(given: object, scope: Scope) -> dict[str, Shape]:
    """What `vars` in $let and `let` in $lookup define."""
    pairs = as_object(given, "a list of variables").items()
    return {_variable(name): expression(value, scope) for name, value in pairs}


def _variable(name: object) -> str:
    if (
        not isinstance(name, str)
        or not name.isascii()
        or not name.isidentifier()
        or not name[0].islower()
    ):
        raise Rejected("parse", "the name of a variable starts with a lower-case letter")
    return name


_SPECIAL: dict[str, Callable[[object, Scope], Shape]] = {
    "$literal": _literal,
    "$cond": _condition,
    "$switch": _switch,
    "$ifNull": _if_null,
    "$filter": _filter,
    "$map": _map,
    "$reduce": _reduce,
    "$let": _let,
}


# Types -------------------------------------------------------------------------------------------


def _comparable(name: str, left: Shape, right: Shape) -> None:
    if not (left.constant or right.constant):
        return
    if any(side.types == {"array"} for side in (left, right)) and left.is_array != right.is_array:
        raise Rejected(
            "type",
            f"{name} compares a whole array with one value{NEVER}; use $in, $filter or $unwind",
        )
    if not fits(left, right):
        raise Rejected("type", f"{name} compares {_names(left)} with {_names(right)}" + NEVER)


NEVER = ", which never matches in MongoDB"


def fits(left: Shape, right: Shape) -> bool:
    """Whether two values could be equal. Unknown types could be anything."""
    kinds = [_kinds(left), _kinds(right)]
    return not all(kinds) or not kinds[0].isdisjoint(kinds[1])


def _kinds(shape: Shape) -> frozenset[str]:
    """Types as $match compares them: numbers are alike. Empty if it could be anything."""
    if shape.is_array or not shape.types or not shape.types - {"null"} <= KNOWN:
        return frozenset()
    found = shape.types - {"null"}
    return found - NUMBERS | {"number"} if found & NUMBERS else found


def _names(shape: Shape) -> str:
    return " or ".join(sorted(shape.types - {"null"})) or "null"


# Conditions --------------------------------------------------------------------------------------


def conditions(query: object, scope: Scope) -> None:
    """Check what $match takes."""
    for name, value in as_object(query, "$match").items():
        if name in ("$and", "$or", "$nor"):
            if not isinstance(value, list) or not value:
                raise Rejected("parse", f"{name} takes a list of conditions")
            for item in value:
                conditions(item, scope)
        elif name == "$expr":
            expression(value, scope)
        elif name.startswith("$"):
            raise refused_operator(name, "$match")
        else:
            _tests(name, field_at(scope.root, name), value, scope)


def _tests(path: str, found: Shape, value: object, scope: Scope) -> None:
    if isinstance(value, dict) and not is_wrapped(value):
        if not value or not all(name.startswith("$") for name in value):
            raise Rejected(
                "value",
                f"comparing {path} with a whole object only matches an exact copy;"
                f' compare its fields one by one, as in "{path}.name"',
            )
        for name, given in value.items():
            _test(path, found, name, given, scope)
    else:
        _equals(path, found, value)


def _test(path: str, found: Shape, name: str, given: object, scope: Scope) -> None:
    if name in FIELD_COMPARISONS:
        _equals(path, found, given)
    elif name in FIELD_LISTS:
        if not isinstance(given, list) or len(given) > MAX_LIST:
            raise Rejected("value", f"{name} takes a list of at most {MAX_LIST} values")
        for item in given:
            _equals(path, found, item)
    elif name == "$not":
        _tests(path, found, as_object(given, "$not"), scope)
    elif name == "$elemMatch":
        _element_matches(path, found, as_object(given, "$elemMatch"), scope)
    elif name in _FORMS:
        accepts, form = _FORMS[name]
        if not accepts(given):
            raise Rejected("value", f"{name} takes {form}")
    else:
        raise refused_operator(name, "$match")


def _element_matches(path: str, found: Shape, given: Mapping[str, Any], scope: Scope) -> None:
    element = found.element or UNKNOWN
    on_the_value = all(name.startswith("$") for name in given)
    if given and on_the_value and given.keys().isdisjoint({"$and", "$or", "$nor", "$expr"}):
        _tests(path, element, given, scope)
    else:
        conditions(given, replace(scope, root=element))


def _equals(path: str, found: Shape, value: object) -> None:
    if isinstance(value, list):
        for item in value:
            literal_type(item)
        return
    given = typed(literal_type(value))
    if found.element and found.types != {"array"}:
        return  # an array in some documents and a single value in others
    held = found.element or found
    if not fits(held, given):
        raise Rejected("type", _wrong_type(path, held, given))


def _wrong_type(path: str, found: Shape, given: Shape) -> str:
    how = ""
    if "date" in found.types:
        how = '; write a date as {"$date": "2026-01-31T00:00:00Z"}'
    elif "objectId" in found.types:
        how = '; write an ObjectId as {"$oid": "<24 hexadecimal digits>"}'
    return f"{path} holds {_names(found)}, and this compares it with {_names(given)}{NEVER}{how}"


def _is_whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


_FORMS: dict[str, tuple[Callable[[Any], bool], str]] = {
    "$exists": (lambda given: isinstance(given, bool), "true or false"),
    "$type": (
        lambda given: (
            isinstance(given, str)
            or (isinstance(given, list) and all(isinstance(item, str) for item in given))
        ),
        "the name of a type, or a list of names",
    ),
    "$regex": (
        lambda given: isinstance(given, str) and len(given) <= MAX_PATTERN,
        f"a pattern of at most {MAX_PATTERN} characters",
    ),
    "$options": (
        lambda given: isinstance(given, str) and set(given) <= set("imsx"),
        "some of the letters i, m, s and x",
    ),
    "$size": (_is_whole, "a whole number"),
    "$mod": (
        lambda given: (
            isinstance(given, list)
            and len(given) == 2
            and all(_is_whole(item) for item in given)
            and given[0] > 0
        ),
        "a divisor and a remainder",
    ),
}
