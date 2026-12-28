"""The local MongoDB: its data is what the ground truth says, and its roles hold on their own."""

import json
import os
from collections import Counter, defaultdict
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from bson import DBRef, Decimal128, ObjectId
from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.errors import OperationFailure

pytestmark = pytest.mark.integration

ROOT = Path(__file__).parents[4]
load_dotenv(ROOT / ".env")

UNAUTHORIZED = 13
Client = MongoClient[dict[str, Any]]
TYPES = {
    ObjectId: "objectId",
    DBRef: "dbRef",
    Decimal128: "decimal",
    datetime: "date",
    bool: "bool",
    int: "int",
    float: "double",
    str: "string",
    dict: "object",
    list: "array",
    type(None): "null",
}


def connect(role: str) -> Client:
    return MongoClient(
        host="127.0.0.1",
        port=int(os.environ.get("DBSAY_MONGO_PORT", "57017")),
        username=f"dbsay_{role}",
        password=os.environ[f"DBSAY_{role.upper()}_PASSWORD"],
        directConnection=True,
        serverSelectionTimeoutMS=5000,
    )


@pytest.fixture(scope="module")
def read() -> Iterator[Client]:
    with connect("read") as client:
        yield client


@pytest.fixture(scope="module")
def write() -> Iterator[Client]:
    with connect("write") as client:
        yield client


@pytest.fixture(scope="module")
def truth() -> dict[str, Any]:
    file = ROOT / "infra/sample-data/shop/generated/ground_truth.json"
    result: dict[str, Any] = json.loads(file.read_text())
    return result


def walk(value: Any, path: str) -> Iterator[tuple[str, str]]:
    yield path, TYPES[type(value)]
    if isinstance(value, dict):
        for name, child in value.items():
            yield from walk(child, f"{path}.{name}")
    elif isinstance(value, list):
        for child in value:
            yield from walk(child, f"{path}[]")


def test_every_collection_holds_what_the_ground_truth_says(read: Client, truth: dict[str, Any]):
    """Also catches a type that changed on the way in, such as a decimal loaded as a double."""
    for name, expected in truth["collections"].items():
        present: Counter[str] = Counter()
        types: dict[str, Counter[str]] = defaultdict(Counter)
        documents = 0
        for document in read["shop"][name].find():
            documents += 1
            found = {pair for key, value in document.items() for pair in walk(value, key)}
            present.update({path for path, _ in found})
            for path, kind in found:
                types[path][kind] += 1
        assert documents == expected["documents"], name
        assert {
            path: {"documents": present[path], "types": dict(types[path])} for path in present
        } == expected["fields"], name


def test_kinds_views_validators_and_indexes(read: Client, truth: dict[str, Any]):
    shop = read["shop"]
    # The server keeps its own bookkeeping collections under system.*.
    listed = {
        each["name"]: each
        for each in shop.list_collections()
        if not each["name"].startswith("system.")
    }
    assert set(listed) == set(truth["collections"]) | set(truth["views"])
    for name, target in truth["views"].items():
        assert (listed[name]["type"], listed[name]["options"]["viewOn"]) == ("view", target)
    for name, expected in truth["collections"].items():
        assert listed[name]["type"] == expected["kind"], name
        assert ("validator" in listed[name]["options"]) == expected["validated"], name
        if expected["kind"] == "timeseries":
            continue  # the server adds an index of its own
        indexes = [
            {"fields": list(index["key"]), "unique": index.get("unique", False)}
            for index in shop[name].list_indexes()
            if index["name"] != "_id_"
        ]
        assert sorted(indexes, key=str) == sorted(expected["indexes"], key=str), name


def test_the_sandbox_starts_as_a_copy(read: Client):
    for name in ("customers", "orders"):
        copy = read["sandbox"][name].count_documents({})
        assert copy == read["shop"][name].count_documents({})


@pytest.mark.parametrize("database", ["shop", "sandbox"])
def test_the_read_role_is_refused_every_write(read: Client, database: str):
    orders = read[database]["orders"]
    attempts = {
        "insert": lambda: orders.insert_one({"number": -1}),
        "update": lambda: orders.update_many({"number": -1}, {"$set": {"status": "paid"}}),
        "delete": lambda: orders.delete_many({"number": -1}),
        "raw delete": lambda: read[database].command(
            "delete", "orders", deletes=[{"q": {"number": -1}, "limit": 0}], rawData=True
        ),
        "raw insert": lambda: read[database].command(
            "insert", "orders", documents=[{"number": -1}], rawData=True
        ),
        "drop": lambda: read[database].drop_collection("dbsay_missing"),
        "create": lambda: read[database].create_collection("dbsay_new"),
        "$out": lambda: list(orders.aggregate([{"$limit": 1}, {"$out": "dbsay_new"}])),
        "$merge": lambda: list(orders.aggregate([{"$limit": 1}, {"$merge": "customers"}])),
    }
    for name, attempt in attempts.items():
        with pytest.raises(OperationFailure) as caught:
            attempt()
        assert caught.value.code == UNAUTHORIZED, name


def test_the_write_role_is_kept_to_the_sandbox(write: Client):
    refused = {
        "read shop": lambda: write["shop"]["orders"].find_one(),
        "write shop": lambda: write["shop"]["orders"].delete_many({"number": -1}),
        "drop sandbox": lambda: write["sandbox"].drop_collection("orders"),
        "index sandbox": lambda: write["sandbox"]["orders"].create_index("status"),
    }
    for name, attempt in refused.items():
        with pytest.raises(OperationFailure) as caught:
            attempt()
        assert caught.value.code == UNAUTHORIZED, name


def test_a_write_in_a_transaction_can_be_rolled_back(write: Client):
    """Needs the replica set: a standalone server refuses transactions."""
    orders = write["sandbox"]["orders"]
    before = orders.count_documents({"number": 1})
    with write.start_session() as session:
        session.start_transaction()
        assert orders.delete_many({"number": 1}, session=session).deleted_count == 1
        assert orders.count_documents({"number": 1}, session=session) == 0
        session.abort_transaction()
    assert before == orders.count_documents({"number": 1}) == 1
