"""Changes to documents: what the guard lets through, and what the model can propose."""

import json
from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from dbsay.adapters.mongodb.writes import _after, has_transactions
from dbsay.errors import GenerationFailed
from dbsay.guard import GuardContext, check
from dbsay.guard.mongo_writes import KINDS, parse_change
from dbsay.llm import FakeLLMClient, LLMResponse, QuestionBudget, ToolCall
from dbsay.models import TableRef
from dbsay.pipeline.generate import SUBMIT_PIPELINE, Draft, Knowledge, Question, Refusal, generate
from dbsay.tools import TableDetails, build_toolbox
from hypothesis import given
from hypothesis import strategies as st
from mongo_shop import check_case, read_cases, shop_context, shop_tables

pytestmark = pytest.mark.unit

CASES = read_cases("mongo_write_cases.jsonl")
DETAILS = {table.ref: TableDetails(table=table) for table in shop_tables()}
ORDERS = TableRef(schema="shop", name="orders")
CANCEL = {"filter": {"number": 7}, "update": {"$set": {"status": "cancelled"}}}


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_safety_case(case: dict[str, Any]):
    decision = check_case(case)
    assert (decision.rule or "none") == case["rule"], decision.reasons
    assert decision.ok == (case["expected"] == "allow")


def test_the_cases_are_distinct():
    assert len({case["id"] for case in CASES}) == len(CASES)
    assert len({json.dumps([case["query"], case.get("mode")]) for case in CASES}) == len(CASES)


@pytest.mark.parametrize(
    "case", [case for case in CASES if case["expected"] == "allow"], ids=lambda case: case["id"]
)
def test_a_checked_change_is_checked_the_same_again(case: dict[str, Any]):
    """The write flow compares hashes of the text, so it may not change on the way."""
    context = shop_context(mode="read_write")
    first = check(json.dumps(case["query"]), context).guarded
    assert first is not None
    assert first.kind == "write"
    second = check(first.sql, context).guarded
    assert second is not None
    assert second.sql == first.sql
    method = next(name for name in case["query"] if name in KINDS)
    change = parse_change(first)
    assert (change.kind, change.target.name) == (KINDS[method], case["query"]["collection"])


def test_a_collection_without_a_key_cannot_be_changed():
    context = replace(shop_context(mode="read_write"), primary_keys={})
    decision = check(json.dumps({"collection": "orders", "update_many": CANCEL}), context)
    assert decision.rule == "write"


JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=5) | st.just("$$NOW"),
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.dictionaries(
            st.sampled_from(
                ["filter", "update", "documents", "$set", "$inc", "status", "_id", "items", "$date"]
            )
            | st.text(max_size=3),
            inner,
            max_size=3,
        )
    ),
    max_leaves=10,
)


@given(st.sampled_from(sorted(KINDS)), JSON)
def test_the_guard_never_crashes_and_never_allows_an_empty_filter(method: str, given: Any):
    decision = check(
        json.dumps({"collection": "orders", method: given}), shop_context(mode="read_write")
    )
    if decision.guarded is not None:
        change = parse_change(decision.guarded)
        assert change.kind == "insert" or change.filter


def test_the_preview_calculates_like_the_server():
    assert _after("$set", 1, None) is None
    assert _after("$unset", 1, "") is None
    assert _after("$inc", 5, -2) == 3
    assert _after("$inc", None, 4) == 4
    assert _after("$mul", None, 4) == 0
    assert _after("$mul", Decimal("9.90"), Decimal("1.10")) == Decimal("10.8900")
    assert _after("$inc", Decimal("0.1"), 0.2) == Decimal("0.3")
    assert _after("$inc", "text", 1) is None


def test_only_replica_sets_and_routers_have_transactions():
    assert has_transactions({"setName": "rs0", "isWritablePrimary": True})
    assert has_transactions({"msg": "isdbgrid"})
    assert not has_transactions({"isWritablePrimary": True})


def propose(
    arguments: dict[str, Any], context: GuardContext, *, tools: bool = True, attempts: int = 1
) -> tuple[Draft | Refusal, FakeLLMClient]:
    text = json.dumps({"collection": "orders", "explanation": "Cancels order 7.", **arguments})
    reply: str | LLMResponse = text
    if tools:
        reply = LLMResponse(tool_calls=(ToolCall(id="c1", name="submit_pipeline", arguments=text),))
    client = FakeLLMClient([reply])
    catalog = SimpleNamespace(table_details=DETAILS.get)
    outcome = generate(
        client,
        Question(text="Cancel order 7", as_of=date(2026, 8, 24)),
        Knowledge(tables=(DETAILS[ORDERS],)),
        context,
        QuestionBudget(),
        toolbox=build_toolbox(context, catalog) if tools else None,
        max_attempts=attempts,
    )
    return outcome, client


@pytest.mark.parametrize("tools", [True, False])
def test_the_model_can_propose_a_change(tools: bool):
    draft, client = propose({"update_many": CANCEL}, shop_context(mode="read_write"), tools=tools)
    assert isinstance(draft, Draft)
    assert draft.guarded.kind == "write"
    assert json.loads(draft.sql) == {"collection": "orders", "update_many": CANCEL}
    assert "Changing data:" in client.requests[0][0].content


def test_a_question_is_still_a_pipeline_when_changes_are_allowed():
    draft, _ = propose({"pipeline": [{"$count": "orders"}]}, shop_context(mode="read_write"))
    assert isinstance(draft, Draft)
    assert draft.guarded.kind == "read"


@pytest.mark.parametrize(
    "extra", [{"pipeline": [{"$count": "n"}]}, {"delete_many": {"filter": {}}}]
)
def test_a_change_together_with_something_else_is_refused(extra: dict[str, Any]):
    with pytest.raises(GenerationFailed, match="guard rule write"):
        propose({"update_many": CANCEL, **extra}, shop_context(mode="read_write"))


def test_without_a_write_credential_the_model_hears_nothing_of_changes():
    with pytest.raises(GenerationFailed):
        propose({"update_many": CANCEL}, shop_context())
    _, client = propose({"pipeline": [{"$count": "orders"}]}, shop_context())
    assert "Changing data:" not in client.requests[0][0].content
    assert "update_many" not in str(client.requests[0])
    assert "update_many" not in str(SUBMIT_PIPELINE.parameters)
