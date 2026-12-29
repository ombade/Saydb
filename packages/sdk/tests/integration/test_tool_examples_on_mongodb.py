"""Every pipeline the tools hand out passes the guard and gives documents on a real server."""

import json
from collections.abc import Iterator
from typing import Any

import pytest
from dbsay.adapters.mongodb.values import decode
from dbsay.evals.local import load_settings
from dbsay.guard import check
from dbsay.tools import load_patterns
from dbsay.tools.dialect_helper import load_dialect_help
from mongo_examples import DATABASE, example_context, example_documents
from pymongo import MongoClient

pytestmark = pytest.mark.integration

EXAMPLES = {
    **{entry.topic: entry.sql for entry in load_dialect_help("mongodb")},
    **{f"pattern-{pattern.name}": pattern.sql for pattern in load_patterns("mongodb")},
}


@pytest.fixture(scope="module")
def database() -> Iterator[Any]:
    """A database of its own, made and dropped by the test admin."""
    settings = load_settings()
    port = settings.ports["mongo"]
    with MongoClient[dict[str, Any]](
        f"mongodb://127.0.0.1:{port}/?directConnection=true",
        username="admin",
        password=settings.passwords["admin"],
        tz_aware=True,
    ) as client:
        client.drop_database(DATABASE)
        for name, documents in example_documents().items():
            client[DATABASE][name].insert_many(documents)
        yield client[DATABASE]
        client.drop_database(DATABASE)


def run(database: Any, text: str) -> list[dict[str, Any]]:
    guarded = check(text, example_context()).guarded
    assert guarded is not None
    query = json.loads(guarded.sql)
    return list(database[query["collection"]].aggregate(decode(query["pipeline"])))


@pytest.mark.parametrize("name", EXAMPLES)
def test_example_runs(database: Any, name: str):
    found = run(database, EXAMPLES[name])
    assert found
    assert "_id" not in found[0]
    assert any(value is not None for value in found[0].values())


def test_some_answers(database: Any):
    """Worked out by hand or in Python from the same documents."""
    documents = example_documents()
    orders = documents["orders"]
    march = [order for order in orders if order["placed_at"].month == 3]
    assert run(database, EXAMPLES["date range filter"]) == [{"orders": len(march)}]
    assert run(database, EXAMPLES["documents without a match"]) == [{"name": "Zoe"}]
    waiting = sum("shipped_at" not in order for order in orders)
    assert run(database, EXAMPLES["missing and null"]) == [{"not_shipped": waiting}]
    assert run(database, EXAMPLES["count distinct"]) == [{"customers": 9}]
    fees = sum(o["shipping_fee"] for o in orders if any(i["unit_price"] > 3 for i in o["items"]))
    name = "pattern-filter by an element without double counting"
    assert run(database, EXAMPLES[name]) == [{"fees": fees}]
    shares = run(database, EXAMPLES["pattern-share of total"])
    assert sum(row["share"] for row in shares) == pytest.approx(100, abs=0.1)
    top = run(database, EXAMPLES["pattern-top n per group"])
    assert [row["category"] for row in top] == [*"AAABBBCCC"]
