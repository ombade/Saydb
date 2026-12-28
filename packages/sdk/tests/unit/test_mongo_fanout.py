"""Pipelines that count a value several times (LLD 22.2)."""

from dataclasses import replace
from typing import Any

import pytest
from mongo_shop import check_shop, read_cases, shop_context

pytestmark = pytest.mark.unit

CASES = read_cases("mongo_fanout_cases.jsonl")
TOTAL = {"$group": {"_id": None, "revenue": {"$sum": "$total"}}}


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_case(case: dict[str, Any]):
    decision = check_shop(case["collection"], *case["pipeline"])
    assert (decision.rule == "fan_out") == (case["expected"] == "double_counts"), decision.reasons
    assert decision.ok == (case["expected"] == "correct")
    reference = case["reference"]
    assert check_shop(reference["collection"], *reference["pipeline"]).ok


def test_there_are_ten_of_each():
    assert [case["expected"] for case in CASES].count("double_counts") == 10
    assert len(CASES) == 20


def test_the_reason_says_what_repeats_and_what_to_do():
    reason = check_shop("orders", {"$unwind": "$items"}, TOTAL).reasons[0]
    assert reason == (
        "stage 2 ($group): $sum would count the same value several times, because $unwind of items"
        " gives one document per element. Group by the document's _id first and keep the value"
        " with $first, or add it up before that stage"
    )


@pytest.mark.parametrize(
    "stage",
    [
        {"$project": {"total": 1}},
        {"$project": {"total": {"$ifNull": ["$total", 0]}}},
        {"$replaceWith": {"total": "$total"}},
        {"$unionWith": {"coll": "orders", "pipeline": [{"$unwind": "$items"}]}},
        {"$match": {"items.quantity": 1}},
    ],
)
def test_other_stages_do_not_hide_it(stage: dict[str, Any]):
    assert check_shop("orders", {"$unwind": "$items"}, stage, TOTAL).rule == "fan_out"


def test_a_value_mixed_with_the_element_is_accepted():
    share = {"$multiply": ["$total", "$items.quantity"]}
    pipeline = [{"$unwind": "$items"}, {"$group": {"_id": None, "x": {"$sum": share}}}]
    assert check_shop("orders", *pipeline).ok


def test_a_lookup_by_a_unique_field_brings_one_document():
    lookup = {"from": "orders", "localField": "order_id", "foreignField": "number", "as": "o"}
    pipeline = [{"$lookup": {**lookup, "foreignField": "_id"}}, {"$unwind": "$o"}]
    messages = {"$group": {"_id": None, "x": {"$sum": {"$size": "$messages"}}}}
    assert check_shop("tickets", *pipeline, messages).ok


def test_without_keys_the_check_is_off():
    context = replace(shop_context(), key_facts=None)
    assert check_shop("orders", {"$unwind": "$items"}, TOTAL, context=context).ok
