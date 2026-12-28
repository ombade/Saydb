"""Documents as columns and rows."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from bson import Binary, DatetimeMS, DBRef, Decimal128, Int64, ObjectId, Regex, Timestamp
from dbsay.adapters.mongodb.flatten import MAX_COLUMNS, flatten, plain
from hypothesis import given
from hypothesis import strategies as st


def test_nested_fields_become_dotted_columns():
    documents = [
        {"_id": {"year": 2026, "month": 3}, "customer": {"name": "Asha", "address": {"city": "A"}}},
        {"_id": {"year": 2026, "month": 4}, "customer": {"name": "Ravi", "address": {"city": "B"}}},
    ]
    assert flatten(documents) == (
        ("_id.year", "_id.month", "customer.name", "customer.address.city"),
        [(2026, 3, "Asha", "A"), (2026, 4, "Ravi", "B")],
    )


def test_a_missing_field_is_none_and_its_column_stays_with_its_siblings():
    documents: list[dict[str, Any]] = [
        {"customer": {"name": "Asha"}, "total": 5},
        {"customer": {"email": "x"}},
    ]
    assert flatten(documents) == (
        ("customer.name", "customer.email", "total"),
        [("Asha", None, 5), (None, "x", None)],
    )


def test_a_null_sub_document_adds_no_column():
    documents: list[dict[str, Any]] = [{"address": None}, {"address": {"city": "Pune"}}]
    assert flatten(documents) == (
        ("address.city",),
        [(None,), ("Pune",)],
    )


def test_a_field_that_is_a_value_here_and_a_document_there_keeps_both():
    documents: list[dict[str, Any]] = [{"address": "Pune"}, {"address": {"city": "Pune"}}]
    assert flatten(documents) == (
        ("address", "address.city"),
        [("Pune", None), (None, "Pune")],
    )


def test_an_array_stays_one_value():
    documents = [{"items": [{"sku": "a", "price": Decimal128("1.50")}], "tags": []}]
    columns, rows = flatten(documents)
    assert columns == ("items", "tags")
    assert rows == [([{"sku": "a", "price": Decimal("1.50")}], [])]


def test_a_field_name_with_a_dot_is_not_mixed_up_with_a_path():
    assert flatten([{"a.b": 1, "a": {"b": 2}}]) == (("a.b", "a.b"), [(1, 2)])


def test_no_documents_and_empty_ones():
    assert flatten([]) == ((), [])
    assert flatten([{"stock": {}}]) == (("stock",), [({},)])
    assert flatten([{}, {}]) == ((), [(), ()])


def test_documents_used_as_maps_stay_whole():
    documents = [{"name": "x", "stock": {str(n): n}} for n in range(MAX_COLUMNS + 1)]
    columns, rows = flatten(documents)
    assert columns == ("name", "stock")
    assert rows[7] == ("x", {"7": 7})


def test_rows_with_too_many_fields_of_their_own_are_one_column():
    documents = [{str(n): n} for n in range(MAX_COLUMNS + 1)]
    columns, rows = flatten(documents)
    assert columns == ("document",)
    assert rows[7] == ({"7": 7},)


def test_the_driver_s_types_are_gone():
    oid = ObjectId()
    now = datetime(2026, 3, 1, tzinfo=UTC)
    uuid = UUID(int=5)
    values: list[tuple[Any, Any]] = [
        (oid, str(oid)),
        (Int64(5), 5),
        (Decimal128("1.10"), Decimal("1.10")),
        (now, now),
        (True, True),
        (uuid, uuid),
        (Binary(b"\x01", 5), b"\x01"),
        (b"\x01", b"\x01"),
        (Timestamp(int(now.timestamp()), 1), now),
        (DatetimeMS(2**60), f"{2**60} ms since 1970"),
        (DBRef("customers", oid), {"$ref": "customers", "$id": str(oid)}),
    ]
    for value, expected in values:
        assert plain(value) == expected
        assert type(plain(value)) is type(expected)
    assert isinstance(plain(Regex("a")), str)


def test_a_reference_is_flattened_too():
    oid = ObjectId()
    assert flatten([{"customer": DBRef("customers", oid)}]) == (
        ("customer.$ref", "customer.$id"),
        [("customers", str(oid))],
    )


NAMES = st.sampled_from(["a", "b", "c", "a.b"])
VALUES = st.recursive(
    st.none() | st.integers(0, 9) | st.lists(st.integers(0, 9), max_size=2),
    lambda inner: st.dictionaries(NAMES, inner, max_size=3),
    max_leaves=12,
)


def leaves(value: Any) -> list[str]:
    if isinstance(value, dict) and value:
        return [leaf for inner in value.values() for leaf in leaves(inner)]
    return [] if value is None else [json.dumps(value)]


@given(st.lists(st.dictionaries(NAMES, VALUES, max_size=3), max_size=5))
def test_no_value_is_lost_or_added(documents: list[dict[str, Any]]):
    columns, rows = flatten(documents)
    assert len(rows) == len(documents)
    for document, row in zip(documents, rows, strict=True):
        assert len(row) == len(columns)
        shown = [leaf for value in row for leaf in leaves(value)]
        assert sorted(shown) == sorted(leaf for v in document.values() for leaf in leaves(v))
