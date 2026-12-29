"""What a document looks like at one point of a pipeline.

MongoDB says nothing about a misspelled field: it matches nothing, or gives null. So the guard
follows the shape of the documents from stage to stage, and checks every path against it.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace

NUMBERS = frozenset({"int", "long", "double", "decimal"})
KNOWN = NUMBERS | {"string", "bool", "date", "objectId"}


@dataclass(frozen=True)
class Shape:
    """A document, a value or an array. Without `types`, nothing is known about the type.

    `element` is what an array holds. `is_open` means there may be fields that aren't listed.
    `at_most_one` marks an array that can't have two elements. `unique` marks a value that no two
    documents share. `repeated` says why the value comes back in several documents, and `constant`
    that no field had a part in it; both are for the fan-out check.
    """

    types: frozenset[str] = frozenset()
    fields: Mapping[str, "Shape"] = field(default_factory=dict)
    element: "Shape | None" = None
    is_open: bool = False
    at_most_one: bool = False
    unique: bool = False
    repeated: str | None = None
    constant: bool = False

    @property
    def is_array(self) -> bool:
        return self.element is not None

    def child(self, name: str) -> "Shape | None":
        """A field by name, also through an array. None if there is no such field."""
        if name in self.fields:
            return self.fields[name]
        if self.element is not None:
            return self.element if name.isdigit() else self.element.child(name)
        return UNKNOWN if self.is_open else None

    def at(self, path: str) -> "Shape | None":
        found: Shape | None = self
        for name in path.split("."):
            found = found.child(name) if found else None
        return found

    def goes_through_array(self, path: str) -> bool:
        """Whether an array lies on the way to the field. The field itself doesn't count."""
        parents = path.split(".")[:-1]
        steps = (self.at(".".join(parents[: end + 1])) for end in range(len(parents)))
        return any(step is not None and step.is_array for step in steps)


UNKNOWN = Shape(is_open=True)


def typed(*types: str) -> Shape:
    return Shape(types=frozenset(types), is_open=not types)


def array_of(element: Shape, *, at_most_one: bool = False) -> Shape:
    return Shape(types=frozenset({"array"}), element=element, at_most_one=at_most_one)


def document(fields: Mapping[str, Shape]) -> Shape:
    return Shape(types=frozenset({"object"}), fields=dict(fields))


def shape_of(columns: Mapping[str, str], unique: Iterable[str] = ()) -> Shape:
    """Build a collection's shape from its paths, such as `items[].sku`, and their types."""
    root = Shape(types=frozenset({"object"}))
    for path, data_type in columns.items():
        steps = [step for name in path.split(".") for step in _steps(name)]
        root = _typed_at(root, steps, frozenset(data_type.split(" | ")))
    for path in unique:
        if "[]" not in path and root.at(path) is not None:
            root = change(root, path, lambda found: replace(found, unique=True))
    return _finished(root)


def _steps(name: str) -> list[str | None]:
    """`items[]` is the field `items` and then, as None, its elements."""
    plain = name.rstrip("[]")
    return [plain, *[None] * ((len(name) - len(plain)) // 2)]


def _typed_at(shape: Shape, steps: list[str | None], types: frozenset[str]) -> Shape:
    if not steps:
        return replace(shape, types=types)
    step, *rest = steps
    if step is None:
        return replace(shape, element=_typed_at(shape.element or Shape(), rest, types))
    inner = _typed_at(shape.fields.get(step, Shape()), rest, types)
    return replace(shape, fields={**shape.fields, step: inner})


def _finished(shape: Shape) -> Shape:
    """Open what the sample couldn't show: empty arrays, empty objects and the deepest level."""
    element = _finished(shape.element) if shape.element else None
    if element is None and "array" in shape.types:
        element = UNKNOWN
    return replace(
        shape,
        fields={name: _finished(inner) for name, inner in shape.fields.items()},
        element=element,
        is_open=not shape.fields and (not shape.types or not shape.types <= KNOWN | {"array"}),
    )


def change(shape: Shape, path: str, edit: Callable[[Shape], Shape]) -> Shape:
    """Replace one field, making it and its parents if they don't exist. Goes through arrays."""
    if shape.element is not None:
        return replace(shape, element=change(shape.element, path, edit))
    name, _, rest = path.partition(".")
    old = shape.fields.get(name, UNKNOWN if shape.is_open else Shape())
    new = change(old, rest, edit) if rest else edit(old)
    types = shape.types if "object" in shape.types or not shape.types else frozenset({"object"})
    return replace(shape, types=types, fields={**shape.fields, name: new})


def without(shape: Shape, path: str) -> Shape:
    if shape.element is not None:
        return replace(shape, element=without(shape.element, path))
    name, _, rest = path.partition(".")
    if name not in shape.fields:
        return shape
    fields = dict(shape.fields)
    inner = fields.pop(name)
    return replace(shape, fields={**fields, name: without(inner, rest)} if rest else fields)


def only(shape: Shape, paths: Iterable[str]) -> Shape:
    """Keep these fields, where they are. The caller has checked that they exist."""
    if shape.element is not None:
        return replace(shape, element=only(shape.element, paths))
    inner: dict[str, list[str]] = {}
    for path in paths:
        name, _, rest = path.partition(".")
        inner.setdefault(name, []).append(rest)
    fields = {}
    for name, rests in inner.items():
        found = shape.fields.get(name, UNKNOWN)
        fields[name] = found if "" in rests else only(found, rests)
    return replace(shape, fields=fields, is_open=False)


def merged(left: Shape, right: Shape) -> Shape:
    """A value that can be either, as after $unionWith."""
    element = left.element or right.element
    if left.element and right.element:
        element = merged(left.element, right.element)
    names = [*left.fields, *(name for name in right.fields if name not in left.fields)]
    return Shape(
        types=left.types | right.types if left.types and right.types else frozenset(),
        fields={
            name: merged(left.fields[name], right.fields[name])
            if name in left.fields and name in right.fields
            else (left.fields.get(name) or right.fields[name])
            for name in names
        },
        element=element,
        is_open=left.is_open or right.is_open,
        repeated=left.repeated and right.repeated,
        constant=left.constant and right.constant,
    )


def everywhere(shape: Shape, edit: Callable[[Shape], Shape]) -> Shape:
    """Apply `edit` to a shape and everything in it."""
    return edit(
        replace(
            shape,
            fields={name: everywhere(inner, edit) for name, inner in shape.fields.items()},
            element=everywhere(shape.element, edit) if shape.element else None,
        )
    )


def fresh(shape: Shape) -> Shape:
    """The same shape in a document of its own, as after $group."""
    return everywhere(
        shape, lambda each: replace(each, repeated=None, unique=False, constant=False)
    )


def repeated(shape: Shape, reason: str) -> Shape:
    return everywhere(
        shape, lambda each: replace(each, repeated=each.repeated or reason, unique=False)
    )
