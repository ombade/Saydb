"""Turn documents into columns and rows for the table view (PRD 11.1).

`{"customer": {"city": "Pune"}}` becomes a column `customer.city`. An array stays one value, since
opening it would add rows the query didn't return.
"""

import datetime
from collections.abc import Iterable, Mapping, Sequence
from typing import Any
from uuid import UUID

from bson import Binary, DatetimeMS, DBRef, Decimal128, Int64, Timestamp

MAX_DEPTH = 8  # as deep as ingestion looks
# Documents used as a map, `{"stock": {"<product id>": 4, ...}}`, can have other fields in each row.
# One column for each would make a table of mostly empty cells and unbounded size.
MAX_COLUMNS = 500
WHOLE = "document"

Table = tuple[tuple[str, ...], list[tuple[Any, ...]]]
Path = tuple[str, ...]
Tree = dict[str, "Tree"]


def flatten(documents: Sequence[Mapping[str, Any]]) -> Table:
    """Columns in the order the fields first appear, with the fields of a sub-document together.

    A field missing from a document is None. With more than MAX_COLUMNS columns, sub-documents
    stay whole, and if that isn't enough each row is one column called "document".
    """
    for depth in (MAX_DEPTH, 1):
        rows = [dict(_cells(document, depth)) for document in documents]
        paths = _paths(rows)
        if len(paths) <= MAX_COLUMNS:
            columns = tuple(".".join(path) for path in paths)
            return columns, [tuple(row.get(path) for path in paths) for row in rows]
    return (WHOLE,), [(plain(document),) for document in documents]


def _cells(document: Mapping[str, Any], depth: int, above: Path = ()) -> Iterable[tuple[Path, Any]]:
    for name, value in document.items():
        path = (*above, name)
        inner = value.as_doc() if isinstance(value, DBRef) else value
        if isinstance(inner, Mapping) and inner and len(path) < depth:
            yield from _cells(inner, depth, path)
        else:
            yield path, plain(value)


def _paths(rows: Sequence[Mapping[Path, Any]]) -> list[Path]:
    tree: Tree = {}
    filled: set[Path] = set()
    for row in rows:
        for path, value in row.items():
            node = tree
            for name in path:
                node = node.setdefault(name, {})
            if value is not None:
                filled.add(path)
    seen = {path for row in rows for path in row}
    # A sub-document that is null in some documents needs no column of its own beside its fields.
    return [
        path
        for path, has_fields in _walk(tree)
        if path in seen and (path in filled or not has_fields)
    ]


def _walk(tree: Tree, above: Path = ()) -> Iterable[tuple[Path, bool]]:
    for name, inner in tree.items():
        path = (*above, name)
        yield path, bool(inner)
        yield from _walk(inner, path)


def plain(value: Any) -> Any:  # noqa: ANN401  (any BSON value)
    """The value without the driver's own types, so that nothing after this needs to know them."""
    match value:
        case None | bool() | str() | float() | datetime.datetime() | UUID():
            return value
        case Int64():
            return int(value)
        case int():
            return value
        case Decimal128():
            return value.to_decimal()
        case Binary():
            return bytes(value)
        case Timestamp():
            return value.as_datetime()
        case DatetimeMS():
            return f"{int(value)} ms since 1970"  # Python has no dates before year 1 or after 9999
        case DBRef():
            return plain(value.as_doc())
        case Mapping():
            return {name: plain(inner) for name, inner in value.items()}
        case list():
            return [plain(inner) for inner in value]
        case bytes():
            return value
    return str(value)
