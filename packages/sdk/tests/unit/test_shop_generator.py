"""The MongoDB sample and its ground truth: schema inference is measured against this file."""

import importlib.util
import json
import sys
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).parents[4] / "infra" / "sample-data" / "shop" / "generate_shop.py"

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def generator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("generate_shop", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["generate_shop"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def output(generator: ModuleType, tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("shop")
    generator.generate(out)
    return out


@pytest.fixture(scope="module")
def collections(output: Path) -> dict[str, list[dict[str, Any]]]:
    return {
        file.stem: [json.loads(line) for line in file.read_text().splitlines()]
        for file in output.glob("*.jsonl")
    }


@pytest.fixture(scope="module")
def truth(output: Path) -> dict[str, Any]:
    result: dict[str, Any] = json.loads((output / "ground_truth.json").read_text())
    return result


def values_at(document: Any, path: str) -> list[Any]:
    """Every value at a ground-truth path, written apart from the generator's own walk."""
    found = [document]
    for part in path.replace("[]", ".[]").split("."):
        if part == "[]":
            found = [element for value in found for element in value]
        else:
            found = [value[part] for value in found if isinstance(value, dict) and part in value]
    return found


def test_two_runs_are_identical(generator: ModuleType, output: Path, tmp_path: Path):
    generator.generate(tmp_path)
    names = sorted(file.name for file in output.iterdir())
    assert sorted(file.name for file in tmp_path.iterdir()) == names
    for name in names:
        assert (tmp_path / name).read_bytes() == (output / name).read_bytes()


def test_field_map_of_a_small_document(generator: ModuleType):
    documents = [
        {"_id": 1, "items": [{"sku": "a"}, {"sku": 2}], "at": {"$date": "2024-01-01T00:00:00Z"}},
        {"_id": 2, "items": [], "at": None, "of": {"$ref": "x", "$id": 1}},
    ]
    assert generator.field_map(documents) == {
        "_id": {"documents": 2, "types": {"int": 2}},
        "at": {"documents": 2, "types": {"date": 1, "null": 1}},
        "items": {"documents": 2, "types": {"array": 2}},
        "items[]": {"documents": 1, "types": {"object": 1}},
        "items[].sku": {"documents": 1, "types": {"int": 1, "string": 1}},
        "of": {"documents": 1, "types": {"dbRef": 1}},
    }


def test_ids_are_unique(collections: dict[str, list[dict[str, Any]]]):
    for name, documents in collections.items():
        ids = {json.dumps(document["_id"]) for document in documents}
        assert len(ids) == len(documents), name


def test_every_reference_points_at_a_document(
    collections: dict[str, list[dict[str, Any]]], truth: dict[str, Any]
):
    for link in truth["references"]:
        targets = {json.dumps(document["_id"]) for document in collections[link["target"]]}
        values = [
            value["$id"] if isinstance(value, dict) and "$ref" in value else value
            for document in collections[link["source"]]
            for value in values_at(document, link["path"])
        ]
        assert values, link
        assert {json.dumps(value) for value in values} <= targets, link


def test_outside_ids_point_at_nothing(
    collections: dict[str, list[dict[str, Any]]], truth: dict[str, Any]
):
    ids = {json.dumps(each["_id"]) for documents in collections.values() for each in documents}
    for decoy in truth["not_references"]:
        values = {
            json.dumps(value)
            for document in collections[decoy["source"]]
            for value in values_at(document, decoy["path"])
        }
        assert values, decoy
        assert not values & ids, decoy


def test_it_is_untidy_in_the_ways_inference_has_to_handle(truth: dict[str, Any]):
    fields = {name: each["fields"] for name, each in truth["collections"].items()}
    assert set(fields["orders"]["placed_at"]["types"]) == {"date", "string"}
    assert set(fields["products"]["weight"]["types"]) == {"int", "string"}
    assert set(fields["reviews"]["rating"]["types"]) == {"int", "string"}
    assert set(fields["customers"]["last_login_at"]["types"]) == {"date", "null"}
    assert fields["tickets"]["customer"]["types"] == {"dbRef": 600}
    assert "items[].discounts[].amount" in fields["orders"]
    # Rare enough to matter, common enough that a sample of 500 sees each one.
    for name, collection in truth["collections"].items():
        for path, field in collection["fields"].items():
            for kind, count in field["types"].items():
                assert count / collection["documents"] > 0.02, (name, path, kind)


def test_an_order_total_is_the_sum_of_its_items(collections: dict[str, list[dict[str, Any]]]):
    for order in collections["orders"]:
        expected = Decimal(0)
        for item in order["items"]:
            expected += Decimal(item["unit_price"]["$numberDecimal"]) * item["quantity"]
            for discount in item.get("discounts", []):
                expected -= Decimal(discount["amount"]["$numberDecimal"])
        assert Decimal(order["total"]["$numberDecimal"]) == expected
        assert expected > 0
