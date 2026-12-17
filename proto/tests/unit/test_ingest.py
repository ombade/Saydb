"""Structural hash, personal-data rules and sampling decisions. The reader is a fake."""

from typing import Any

import pytest
from proto.guard.models import TableRef
from proto.ingest.hashing import structural_hash
from proto.ingest.models import ForeignKey, IndexRecord, RawColumn, RawTable
from proto.ingest.pii import has_personal_name, has_personal_values, is_free_text
from proto.ingest.sampling import DistinctValues, profile_columns

pytestmark = pytest.mark.unit

RENTAL = RawTable(
    ref=TableRef(schema="public", name="rental"),
    kind="table",
    columns=(
        RawColumn(name="rental_id", data_type="integer", nullable=False),
        RawColumn(name="return_date", data_type="timestamp with time zone", nullable=True),
        RawColumn(name="status", data_type="text", nullable=False),
    ),
    primary_key=("rental_id",),
    comment="One row per disc rented out.",
    row_estimate=16044,
)


def changed(**fields: Any) -> RawTable:
    return RENTAL.model_copy(update=fields)


def test_hash_is_stable():
    copy = RawTable.model_validate_json(RENTAL.model_dump_json(by_alias=True))
    assert structural_hash(copy) == structural_hash(RENTAL)


def test_hash_ignores_row_counts_and_plain_indexes():
    index = IndexRecord(name="i", columns=("return_date",), unique=False)
    assert structural_hash(changed(row_estimate=1, indexes=(index,))) == structural_hash(RENTAL)


@pytest.mark.parametrize(
    "fields",
    [
        {"columns": (*RENTAL.columns, RawColumn(name="x", data_type="text", nullable=True))},
        {"columns": RENTAL.columns[::-1]},
        {"columns": (RENTAL.columns[0].model_copy(update={"data_type": "bigint"}),)},
        {"columns": (RENTAL.columns[0].model_copy(update={"comment": "key"}),)},
        {"comment": "Changed."},
        {"primary_key": ()},
        {"kind": "view"},
        {"indexes": (IndexRecord(name="u", columns=("status",), unique=True),)},
        {
            "foreign_keys": (
                ForeignKey(columns=("status",), target=RENTAL.ref, target_columns=("status",)),
            )
        },
    ],
)
def test_hash_changes_with_the_structure(fields: dict[str, Any]):
    assert structural_hash(changed(**fields)) != structural_hash(RENTAL)


@pytest.mark.parametrize(
    ("table", "column", "data_type"),
    [
        ("customer", "email", "text"),
        ("customer", "homePhone", "varchar(20)"),
        ("customer", "First_Name", "text"),
        ("address", "address2", "text"),
        ("customer_list", "zip code", "text"),
        ("orders", "ship_postal_code", "text"),
        ("employees", "salary", "numeric(10,2)"),
        ("people", "passport_id", "bigint"),
        ("staff_list", "name", "text"),
        ("users", "name", "text"),
    ],
)
def test_personal_names(table: str, column: str, data_type: str):
    assert has_personal_name(table, column, data_type)


@pytest.mark.parametrize(
    ("table", "column", "data_type"),
    [
        ("customer", "address_id", "integer"),
        ("category", "name", "text"),
        ("invoice", "company", "text"),
        ("film", "description", "text"),
        ("rental", "status", "text"),
        ("shipment", "shipping_method", "text"),
    ],
)
def test_names_that_only_look_personal(table: str, column: str, data_type: str):
    assert not has_personal_name(table, column, data_type)


@pytest.mark.parametrize(
    "value",
    [
        "a@b.org",
        "+44 20 7946 0958",
        "28303384290",
        "4111 1111 1111 1111",
        "10.0.0.5",
        "2001:db8::1",
    ],
)
def test_personal_values(value: str):
    assert has_personal_values([value])


@pytest.mark.parametrize(
    "value", ["PG-13", "2022-07-01", "2022-07-01 10:00:00", "12345", "1.5", "Boksburg", "", "7"]
)
def test_harmless_values(value: str):
    assert not has_personal_values([value])


def test_one_stray_email_does_not_flag_a_column():
    assert not has_personal_values(["a@b.org"] + ["shipped"] * 9)
    assert has_personal_values(["a@b.org"] * 2 + ["shipped"] * 8)
    assert not has_personal_values([])


def test_card_number_needs_a_valid_check_digit():
    assert has_personal_values(["4111111111111111"])
    assert not has_personal_values(["4111111111111112"])


@pytest.mark.parametrize(
    ("column", "data_type", "expected"),
    [
        ("notes", "text", True),
        ("notes", "varchar(500)", True),
        ("notes", "varchar(20)", False),
        ("settings", "jsonb", True),
        ("status", "text", False),
    ],
)
def test_free_text(column: str, data_type: str, expected: bool):
    assert is_free_text(column, data_type) is expected


class FakeReader:
    def __init__(self, values: dict[str, list[str]], rows: int = 100) -> None:
        self.values = values
        self.rows = rows
        self.read: set[str] = set()

    def first_values(self, table: TableRef, column: str, limit: int) -> list[str]:
        self.read.add(column)
        return self.values.get(column, [])[:limit]

    def distinct_values(
        self, table: TableRef, column: str, limit: int, sample_rows: int
    ) -> tuple[list[str], int]:
        self.read.add(column)
        return sorted(set(self.values.get(column, [])))[:limit], self.rows


def orders(*named: tuple[str, str]) -> RawTable:
    columns = [RawColumn(name=name, data_type=kind, nullable=True) for name, kind in named]
    return RawTable(
        ref=TableRef(schema="shop", name="orders"),
        kind="table",
        columns=tuple(columns),
    )


def test_personal_columns_are_never_read():
    table = orders(("email", "text"), ("total", "numeric"), ("status", "text"))
    reader = FakeReader({"email": ["a@b.org"], "status": ["open", "paid", "open"]})
    profiles = profile_columns(table, reader)
    assert reader.read == {"status"}
    assert profiles["email"].pii == "likely"
    assert profiles["status"].distinct == DistinctValues(values=("open", "paid"), complete=True)


def test_column_with_personal_values_is_flagged_and_keeps_none():
    reader = FakeReader({"reference": ["a@b.org", "c@d.org"]})
    profile = profile_columns(orders(("reference", "text")), reader)["reference"]
    assert (profile.pii, profile.distinct) == ("likely", None)


def test_free_text_is_checked_for_personal_data_but_not_sampled():
    reader = FakeReader({"notes": ["call back", "call back"]})
    profile = profile_columns(orders(("notes", "text")), reader)["notes"]
    assert (profile.pii, profile.distinct) == ("none", None)


def test_overrides_win_in_both_directions():
    reader = FakeReader({"email": ["a@b.org"], "status": ["open"]})
    table = orders(("email", "text"), ("status", "text"))
    profiles = profile_columns(table, reader, overrides={"email": "none", "status": "confirmed"})
    assert profiles["email"].distinct is not None
    assert profiles["status"].distinct is None
    assert "status" not in reader.read


def test_limits_on_what_counts_as_a_choice():
    table = orders(("status", "text"))
    many = FakeReader({"status": [f"s{n:02}" for n in range(26)]})
    assert profile_columns(table, many)["status"].distinct is None
    assert profile_columns(table, FakeReader({"status": ["x" * 101]}))["status"].distinct is None
    partial = profile_columns(table, FakeReader({"status": ["open"]}, rows=10_000))["status"]
    assert partial.distinct is not None
    assert not partial.distinct.complete


def test_sampled_values_stay_out_of_repr():
    assert "open" not in repr(DistinctValues(values=("open",), complete=True))
