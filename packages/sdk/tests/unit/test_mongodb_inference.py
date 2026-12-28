"""Field maps from documents. The shop's ground truth is checked in the integration tests."""

import datetime
import re
import uuid
from typing import Any

import pytest
from bson import Binary, Code, DBRef, Decimal128, Int64, MaxKey, MinKey, ObjectId, Regex, Timestamp
from dbsay.adapters.mongodb import inference
from dbsay.adapters.mongodb.inference import FieldInfo, infer_fields, type_of, with_validator
from dbsay.guard import GuardContext
from dbsay.ingestion.hashing import structural_hash
from dbsay.ingestion.pii import has_personal_name
from dbsay.ingestion.sampling import profile_columns
from dbsay.models import RawColumn, RawTable, TableRef
from dbsay.tools.schema_lookup import TableDetails, describe_table

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("value", "name"),
    [
        (True, "bool"),
        (1, "int"),
        (Int64(1), "long"),
        (1.5, "double"),
        ("x", "string"),
        (Code("function() {}"), "javascript"),
        (datetime.datetime.now(datetime.UTC), "date"),
        (ObjectId(), "objectId"),
        (Decimal128("1.50"), "decimal"),
        (DBRef("customers", 1), "dbRef"),
        (b"x", "binData"),
        (Binary(b"x", 5), "binData"),
        (uuid.uuid4(), "binData"),
        (Timestamp(1, 1), "timestamp"),
        (Regex("x"), "regex"),
        (re.compile("x"), "regex"),
        (MinKey(), "minKey"),
        (MaxKey(), "maxKey"),
        ({}, "object"),
        ([], "array"),
        (None, "null"),
        (object(), "unknown"),
    ],
)
def test_type_names(value: object, name: str):
    assert type_of(value) == name


def test_paths_types_and_presence():
    found = infer_fields(
        [
            {"_id": 1, "items": [{"sku": "a"}, {"sku": 2}, {"sku": "b"}], "at": None},
            {"_id": 2, "items": [], "at": "2024-01-01", "address": {"city": "Pune"}},
        ]
    )
    assert found.documents == 2
    assert found.fields == {
        "_id": FieldInfo(2, {"int": 2}),
        "items": FieldInfo(2, {"array": 2}),
        "items[]": FieldInfo(1, {"object": 1}),
        # Counts documents: three elements in one document are one.
        "items[].sku": FieldInfo(1, {"string": 1, "int": 1}),
        "at": FieldInfo(2, {"null": 1, "string": 1}),
        "address": FieldInfo(1, {"object": 1}),
        "address.city": FieldInfo(1, {"string": 1}),
    }
    assert found.presence("address.city") == 0.5
    assert found.fields["items[].sku"].type_name == "int | string"
    assert found.fields["at"].type_name == "string"


def test_a_field_that_is_always_null():
    assert infer_fields([{"x": None}]).fields["x"].type_name == "null"


def test_an_empty_collection_has_no_fields():
    found = infer_fields([])
    assert (found.documents, found.fields) == (0, {})


def test_names_a_pipeline_cannot_use_are_left_out():
    found = infer_fields([{"a.b": 1, "$set": 1, "": 1, "x[]": 1, "ok": {"c.d": 1, "e": 1}}])
    assert list(found.fields) == ["ok", "ok.e"]


def test_deep_documents_stop_somewhere():
    document: dict[str, Any] = {}
    for _ in range(50):
        document = {"a": document}
    assert len(infer_fields([document]).fields) == inference.MAX_DEPTH


def test_a_document_used_as_a_dictionary_does_not_crowd_out_real_fields():
    documents = [
        {"visits": {f"day-{number}-{day}": 1 for day in range(100)}, "last": "x"}
        for number in range(20)
    ]
    found = infer_fields(documents)
    assert len(found.fields) == inference.MAX_PATHS
    assert {"visits", "last"} <= set(found.fields)


SCHEMA = {
    "required": ["name", "contact"],
    "properties": {
        "name": {"bsonType": "string", "description": "Trading name"},
        "rank": {"bsonType": ["int", "null"]},
        "score": {"type": "number"},
        "contact": {
            "bsonType": "object",
            "required": ["email"],
            "properties": {"email": {"bsonType": "string"}, "fax": {}},
        },
        "tags": {"bsonType": "array", "items": {"bsonType": "string"}},
        "never": {"bsonType": "date"},
    },
}


def test_a_validator_decides_types_and_the_sample_fills_the_gaps():
    sample = infer_fields(
        [{"name": 5, "contact": {"email": "x", "fax": 1}, "tags": [], "extra": True}]
    )
    fields = with_validator(sample, SCHEMA).fields
    assert fields["name"] == FieldInfo(1, {"string": 1}, True, "Trading name")
    assert fields["contact.email"].required
    assert fields["contact.fax"].types == {"int": 1}  # the schema gives no type
    assert fields["tags[]"].type_name == "string"
    assert not fields["tags[]"].required
    assert fields["score"].type_name == "number"
    assert (fields["rank"].type_name, fields["rank"].required) == ("int", False)
    assert (fields["never"].documents, fields["never"].type_name) == (0, "date")
    assert fields["extra"].type_name == "bool"


def test_fields_under_an_optional_one_are_optional():
    schema = {"properties": {"a": {"required": ["b"], "properties": {"b": {"bsonType": "int"}}}}}
    assert not with_validator(infer_fields([]), schema).fields["a.b"].required


# How the rest of ingestion treats paths


def collection(*columns: RawColumn) -> RawTable:
    ref = TableRef(schema="shop", name="orders")
    return RawTable(ref=ref, kind="collection", columns=columns)


def field(name: str, data_type: str, presence: float | None = None) -> RawColumn:
    return RawColumn(name=name, data_type=data_type, nullable=True, presence=presence)


@pytest.mark.parametrize(
    ("path", "data_type", "personal"),
    [
        ("shipping.address.city", "string", True),
        ("contact.name", "string", True),
        ("contact.email", "string", True),
        ("name.first", "string", False),  # `orders` isn't about people; `customers` is, below
        ("items[].product_id", "string", False),
        ("payment.card_last4", "string", True),
        ("shipping.tracking_id", "int", False),
    ],
)
def test_personal_paths(path: str, data_type: str, personal: bool):
    assert has_personal_name("orders", path, data_type) == personal


def test_a_name_document_about_people_is_personal():
    assert has_personal_name("customers", "name.first", "string")


def test_only_plain_text_fields_have_their_values_read():
    asked: list[str] = []

    class Reader:
        def first_values(self, table: TableRef, column: str, limit: int) -> list[str]:
            asked.append(column)
            return ["x"]

        def distinct_values(
            self, table: TableRef, column: str, limit: int, sample_rows: int
        ) -> tuple[list[str], int]:
            return ["x"], 1

    columns = (
        field("status", "string"),
        field("weight", "int | string"),
        field("customer_id", "objectId"),
        field("items", "array"),
        field("email", "string"),
    )
    profiles = profile_columns(collection(*columns), Reader())
    assert asked == ["status"]
    assert profiles["status"].distinct is not None


def test_presence_does_not_change_the_structural_hash():
    hashes = {
        structural_hash(collection(field("a", "int", share))) for share in (None, 0.5, 0.51, 1.0)
    }
    assert len(hashes) == 1
    assert structural_hash(collection(field("a", "string"))) not in hashes


def test_the_model_is_told_how_often_a_field_is_there():
    table = collection(field("a", "int", 1.0), field("b", "int", 0.352), field("c", "int", 0.001))
    text = describe_table(
        TableDetails(table=table), GuardContext(tables={table.ref: {}}, dialect="mongodb")
    )
    assert "a int\n" in text
    assert "b int, in 35% of documents" in text
    assert "c int, in under 1% of documents" in text


def test_the_order_of_documents_does_not_matter():
    documents = [{"_id": 1, "b": {"y": 1, "x": 1}}, {"_id": 2, "a": 1, "b": {"x": 1}}]
    orders = [list(infer_fields(each).fields) for each in (documents, documents[::-1])]
    assert orders[0] == orders[1] == ["_id", "a", "b", "b.x", "b.y"]
