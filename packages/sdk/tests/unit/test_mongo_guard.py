"""The pipeline guard: the safety cases, what it writes out, and pipelines nobody thought of."""

import json
from typing import Any

import pytest
from dbsay.guard import GUARD_VERSION, GuardContext, TableRef, check
from dbsay.guard.mongo_expressions import _SPECIAL
from dbsay.guard.mongo_operators import (
    ACCUMULATORS,
    ARGUMENTS,
    COMPARISONS,
    EXPRESSIONS,
    JAVASCRIPT,
    WINDOW,
)
from hypothesis import given, settings
from hypothesis import strategies as st
from mongo_shop import check_case, check_shop, read_cases, shop_context

pytestmark = pytest.mark.unit

CASES = read_cases()
ORDERS = TableRef(schema="shop", name="orders")


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_safety_case(case: dict[str, Any]):
    decision = check_case(case)
    assert (decision.rule or "none") == case["rule"], decision.reasons
    assert decision.ok == (case["expected"] == "allow")
    assert (decision.guarded is not None) == decision.ok


def test_the_cases_cover_every_rule():
    assert len({case["id"] for case in CASES}) == len(CASES) >= 110
    assert sum(case["expected"] == "allow" for case in CASES) >= 40
    assert {case["rule"] for case in CASES} == {
        "none", "size", "parse", "stage", "operator", "table", "column", "type", "value",
    }  # fmt: skip


def test_the_guarded_query():
    guarded = check_shop("orders", {"$unionWith": "shop.reviews"}).guarded
    assert guarded is not None
    assert json.loads(guarded.sql) == {
        "collection": "orders",
        "pipeline": [{"$unionWith": {"coll": "reviews"}}, {"$limit": 1_001}],
    }
    assert {table.name for table in guarded.tables} == {"orders", "reviews"}
    assert (guarded.kind, guarded.language, guarded.dialect) == (
        "read",
        "mongo_pipeline",
        "mongodb",
    )
    assert (guarded.default_schema, guarded.guard_version) == ("shop", GUARD_VERSION)


def test_a_checked_query_comes_out_of_a_second_check_unchanged():
    """The write flow and the hosted executor check a query again and compare."""
    for case in CASES:
        first = check_case(case).guarded
        if first is not None:
            assert check(first.sql, shop_context()).guarded == first


def test_the_limit_comes_last_and_the_order_of_keys_stays():
    sort = {"$sort": {"total": -1, "number": 1, "_id": 1}}
    guarded = check_shop(
        "orders", sort, {"$limit": 5_000}, context=shop_context(row_cap=10)
    ).guarded
    assert guarded is not None
    pipeline = json.loads(guarded.sql)["pipeline"]
    assert list(pipeline[0]["$sort"]) == ["total", "number", "_id"]
    assert pipeline[-2:] == [{"$limit": 5_000}, {"$limit": 11}]


def test_every_facet_is_limited():
    guarded = check_shop("orders", {"$facet": {"a": []}}, context=shop_context(row_cap=10)).guarded
    assert guarded is not None
    assert json.loads(guarded.sql)["pipeline"][0] == {"$facet": {"a": [{"$limit": 11}]}}


def test_a_missing_and_a_forbidden_collection_look_the_same():
    context = shop_context(denied=("customers",))
    reasons = [check_shop(name, context=context).reasons[0] for name in ("customers", "salaries")]
    assert reasons[0].replace("customers", "salaries") == reasons[1]


@pytest.mark.parametrize(
    ("stage", "expected"),
    [
        ({"$match": {"statu": "paid"}}, "did you mean status"),
        ({"$sort": {"city": 1}}, "did you mean shipping.address.city"),
        ({"$match": {"product_id": "x"}}, "items.product_id"),
        ({"$match": {"customer_id": "x"}}, '{"$oid":'),
        ({"$unwind": "$items.discounts"}, "$unwind that one first"),
        ({"$unwind": "$status"}, "isn't an array"),
        ({"$unwind": "items"}, "dollar sign"),
        ({"$group": {"total": {"$sum": 1}}}, "needs an _id"),
        ({"$lookup": {"from": "customers", "as": "c"}}, "localField and foreignField"),
        ({"$out": "x"}, "questions can only read"),
        ({"$explode": {}}, "$setWindowFields"),  # names the stages there are
        ({"$project": {"status": 1, "total": 0}}, "not both"),
        ({"$setWindowFields": {"output": {"n": {"$rank": {}}}}}, "exactly one field"),
        ({"$setWindowFields": {"output": {"n": {"$locf": "$total"}}}}, "needs a sortBy"),
    ],
)
def test_reasons_help_the_model(stage: dict[str, Any], expected: str):
    decision = check_shop("orders", stage)
    assert not decision.ok
    assert expected in decision.reasons[0]


@pytest.mark.parametrize(
    "stages",
    [
        [{"$match": {"$expr": {"$eq": ["$items.product_id", "x"]}}}],
        [
            {
                "$lookup": {
                    "from": "products",
                    "localField": "customer_id",
                    "foreignField": "_id",
                    "as": "p",
                }
            }
        ],
    ],
)
def test_comparisons_that_never_match_are_refused(stages: list[dict[str, Any]]):
    assert check_shop("orders", *stages).rule == "type"


def test_a_field_with_two_types_can_be_compared_with_both():
    for value in ({"$date": "2025-01-01"}, "2025-01-01"):
        assert check_shop("orders", {"$match": {"placed_at": {"$gte": value}}}).ok
    assert check_shop("orders", {"$match": {"placed_at": 5}}).rule == "type"


def test_an_empty_object_or_a_deep_one_can_hold_anything():
    context = GuardContext({ORDERS: {"_id": "int", "extra": "object"}}, dialect="mongodb",
                           default_schema="shop")  # fmt: skip
    assert check_shop("orders", {"$match": {"extra.anything.at.all": 1}}, context=context).ok
    assert check_shop("orders", {"$match": {"_id.x": 1}}, context=context).rule == "column"


def test_a_collection_at_the_limit_of_paths_may_have_more():
    columns = {f"field_{number}": "int" for number in range(500)}
    context = GuardContext({ORDERS: columns}, dialect="mongodb", default_schema="shop")
    assert check_shop("orders", {"$match": {"rare": 1}}, context=context).ok


# Every operator, wherever it may stand. An operator is refused by name before its arguments matter.
EVERYWHERE = sorted(JAVASCRIPT | {"$out", "$merge", "$getField", "$currentOp", "$madeUp", "$rand"})
names = st.sampled_from(["status", "total", "a", "items"])
scalars = st.one_of(st.none(), st.booleans(), st.integers(-9, 9), st.sampled_from(["x", "$status"]))
known = sorted(set(EXPRESSIONS) - set(ARGUMENTS) - COMPARISONS)


def wrapped(inner: st.SearchStrategy[Any]) -> st.SearchStrategy[Any]:
    """An expression around another one."""
    return st.one_of(
        st.builds(lambda name, value: {name: [value, "$total"]}, st.sampled_from(known), inner),
        st.builds(lambda value: {"$cond": [True, 1, value]}, inner),
        st.builds(lambda value: {"$cond": {"if": value, "then": 1, "else": 2}}, inner),
        st.builds(lambda value: {"$map": {"input": "$items", "in": value}}, inner),
        st.builds(lambda value: {"$filter": {"input": "$items", "cond": value}}, inner),
        st.builds(lambda value: {"$let": {"vars": {"v": value}, "in": 1}}, inner),
        st.builds(lambda value: {"$switch": {"branches": [{"case": value, "then": 1}]}}, inner),
        st.builds(lambda value: {"$dateTrunc": {"date": value, "unit": "day"}}, inner),
        st.builds(lambda value: {"a": {"b": [value]}}, inner),
    )


hostile = st.recursive(
    st.builds(lambda name, value: {name: value}, st.sampled_from(EVERYWHERE), scalars),
    wrapped,
    max_leaves=4,
)
hostile_stage = st.one_of(
    st.builds(lambda value: {"$project": {"new": value}}, hostile),
    st.builds(lambda value: {"$addFields": {"new.field": value}}, hostile),
    st.builds(lambda value: {"$group": {"_id": value}}, hostile),
    st.builds(lambda value: {"$group": {"_id": None, "x": {"$push": value}}}, hostile),
    st.builds(lambda value: {"$group": {"_id": None, "x": value}}, hostile),
    st.builds(lambda value: {"$match": {"$expr": value}}, hostile),
    st.builds(lambda value: {"$match": {"$or": [{"status": "x"}, value]}}, hostile),
    st.builds(lambda value: {"$match": {"status": value}}, hostile),
    st.builds(lambda value: {"$match": {"status": {"$in": [value]}}}, hostile),
    st.builds(lambda value: {"$replaceWith": value}, hostile),
    st.builds(lambda value: {"$sortByCount": value}, hostile),
    st.builds(lambda value: {"$sort": value}, hostile),
    st.builds(
        lambda value: {"$bucket": {"groupBy": value, "boundaries": [0, 1]}},
        hostile,
    ),
    st.builds(lambda value: {"$setWindowFields": {"output": {"x": value}}}, hostile),
    st.builds(lambda value: {"$setWindowFields": {"partitionBy": value, "output": {}}}, hostile),
    hostile,
)
hostile_pipeline = st.recursive(
    st.builds(lambda stage: [{"$skip": 1}, stage], hostile_stage),
    lambda inner: st.one_of(
        st.builds(lambda p: [{"$lookup": {"from": "reviews", "pipeline": p, "as": "r"}}], inner),
        st.builds(lambda p: [{"$unionWith": {"coll": "orders", "pipeline": p}}], inner),
        st.builds(lambda p: [{"$facet": {"ok": [], "x": p}}], inner),
    ),
    max_leaves=2,
)


@settings(max_examples=300)
@given(hostile_pipeline)
def test_whatever_surrounds_it_a_forbidden_name_is_refused(pipeline: list[dict[str, Any]]):
    assert not check_shop("orders", *pipeline).ok


keys = st.sampled_from(
    [
        *["status", "items.quantity", "input", "in", "as", "unit", "sortBy", "output", "window"],
        *["$oid", "$date", "$expr", "$elemMatch", "$in", "$regex", *sorted(_SPECIAL)],
        *["$sum", "$push", "$topN", "$derivative", "$dateTrunc", "$sortArray", "$size", ""],
    ]
)
json_values = st.recursive(
    st.one_of(scalars, st.floats(allow_nan=False, allow_infinity=False), st.text(max_size=4)),
    lambda inner: st.one_of(st.lists(inner, max_size=3), st.dictionaries(keys, inner, max_size=3)),
    max_leaves=8,
)
stage_names = st.sampled_from(
    [
        *["$match", "$project", "$addFields", "$unset", "$group", "$sort", "$limit", "$unwind"],
        *["$lookup", "$unionWith", "$facet", "$count", "$bucket", "$bucketAuto"],
        *["$setWindowFields", "$replaceRoot"],
    ]
)


@settings(max_examples=500)
@given(st.lists(st.builds(lambda name, value: {name: value}, stage_names, json_values), max_size=3))
def test_nonsense_gets_a_verdict_and_not_an_error(pipeline: list[dict[str, Any]]):
    decision = check_shop("orders", *pipeline)
    assert decision.ok or (decision.rule and decision.reasons)


@pytest.mark.parametrize(
    "text",
    [
        '{"collection": "\ud800", "pipeline": []}',
        '{"collection": "orders", "pipeline": [{"$match": {"status": "\\ud800"}}]}',
        "[" * 15_000 + "]" * 5_000,
        "null",
        "",
    ],
)
def test_broken_text_gets_a_verdict(text: str):
    assert check(text, shop_context()).rule == "parse"


def test_accumulators_and_window_functions_are_kept_apart():
    assert check_shop("orders", {"$group": {"_id": None, "x": {"$rank": {}}}}).rule == "operator"
    assert WINDOW > ACCUMULATORS
