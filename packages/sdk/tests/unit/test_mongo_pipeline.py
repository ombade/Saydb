"""Questions about MongoDB, from the prompt to the answer, with a scripted model."""

import json
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest
from dbsay.adapters.base import ReadResult
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.errors import GenerationFailed
from dbsay.guard import GuardedQuery
from dbsay.ingestion.pipeline import ingest
from dbsay.llm import FakeLLMClient, LLMResponse, QuestionBudget, ToolCall
from dbsay.models import DistinctValues, GlossaryTerm, TableRef
from dbsay.pipeline.generate import (
    Draft,
    Example,
    Knowledge,
    Question,
    Refusal,
    generate,
)
from dbsay.pipeline.orchestrator import Answer, Catalog, Clarification, Pipeline, PipelineConfig
from dbsay.pipeline.result_checks import check_result
from dbsay.pipeline.understand import Calendar
from dbsay.retrieval.hybrid import Retriever
from dbsay.retrieval.knowledge import KnowledgeBase, KnowledgeConfig
from dbsay.store.sqlite import SqliteStateStore
from dbsay.tools import TableDetails, build_toolbox, load_patterns
from mongo_shop import check_shop, shop_context, shop_tables

pytestmark = pytest.mark.unit

ORDERS = TableRef(schema="shop", name="orders")
DETAILS = {table.ref: TableDetails(table=table) for table in shop_tables()}
QUESTION = Question(text="How many paid orders?", as_of=date(2026, 8, 24))
PAID: list[dict[str, Any]] = [{"$match": {"status": "paid"}}, {"$count": "orders"}]
COMPLETE = json.dumps({"status": "complete"})
STATUSES = DistinctValues(values=("cancelled", "paid"), complete=True)


def submission(pipeline: list[dict[str, Any]], collection: str = "orders") -> dict[str, Any]:
    return {"collection": collection, "pipeline": pipeline, "explanation": "Counts them."}


def call(name: str, arguments: dict[str, Any]) -> LLMResponse:
    return LLMResponse(
        tool_calls=(ToolCall(id="call-1", name=name, arguments=json.dumps(arguments)),)
    )


def run(
    *replies: str | LLMResponse, tools: bool = True, knowledge: Knowledge | None = None
) -> tuple[Draft | Refusal, FakeLLMClient]:
    client = FakeLLMClient(replies)
    context = shop_context()
    catalog = SimpleNamespace(table_details=DETAILS.get)
    outcome = generate(
        client,
        QUESTION,
        knowledge or Knowledge(tables=(DETAILS[ORDERS],)),
        context,
        QuestionBudget(),
        toolbox=build_toolbox(context, catalog) if tools else None,
    )
    return outcome, client


def test_a_submitted_pipeline_becomes_a_draft():
    draft, _ = run(call("submit_pipeline", submission(PAID)))
    assert isinstance(draft, Draft)
    assert draft.sql == (
        '{"collection": "orders", "pipeline": [\n'
        '  {"$match": {"status": "paid"}},\n'
        '  {"$count": "orders"}\n'
        "]}"
    )
    assert json.loads(draft.guarded.sql)["pipeline"] == [*PAID, {"$limit": 1_001}]
    assert draft.tables_used == (ORDERS,)


def test_a_wrong_field_goes_back_to_the_model():
    """MongoDB would have counted 0 orders and said nothing."""
    draft, client = run(
        call("submit_pipeline", submission([{"$match": {"state": "paid"}}])),
        call("submit_pipeline", submission(PAID)),
    )
    assert isinstance(draft, Draft)
    feedback = client.requests[1][-1].content
    assert feedback.startswith("Attempt 1 of 3: rejected by rule column: stage 1 ($match)")


def test_three_wrong_pipelines_are_enough():
    wrong = call("submit_pipeline", submission([{"$out": "copy"}]))
    with pytest.raises(GenerationFailed, match="guard rule stage"):
        run(wrong, wrong, wrong)


def test_the_prompt():
    knowledge = Knowledge(
        tables=(DETAILS[ORDERS],),
        glossary=(
            GlossaryTerm(term="paid", definition="money is in", sql_hint='{"status": "paid"}'),
        ),
        examples=(
            Example(question="all orders", sql='{"collection": "orders", "pipeline": []}'),
            Example(question="old one", sql='{"collection": "gone", "pipeline": []}'),
        ),
        patterns=tuple(load_patterns("mongodb")[:1]),
    )
    _, client = run(call("submit_pipeline", submission(PAID)), knowledge=knowledge)
    system = client.requests[0][0]
    assert system.prompt == "generate_pipeline.v1"
    assert "MongoDB aggregation pipeline" in system.content
    assert "collection shop.orders" in system.content
    assert "items[].product_id string" in system.content
    assert 'in a pipeline: {"status": "paid"}' in system.content
    assert "Question: all orders\nPipeline: {" in system.content
    assert "old one" not in system.content  # its collection is gone
    assert "submit_pipeline" in system.content
    assert not {"SELECT", "submit_sql", "JOIN"} & set(system.content.replace(",", " ").split())


def test_messages_name_the_right_tool():
    _, client = run("I think it is 7.", call("submit_pipeline", submission(PAID)))
    assert "Call submit_pipeline or cannot_answer." in client.requests[1][-1].content


def test_a_model_that_sends_sql_is_told_what_to_send():
    _, client = run(
        call("submit_sql", {"sql": "select 1"}),
        call("submit_pipeline", {"sql": "select 1"}),
        call("submit_pipeline", submission(PAID)),
    )
    assert "there is no tool 'submit_sql'" in client.requests[1][-1].content
    assert "Send a JSON object with: collection, pipeline" in client.requests[2][-1].content


def test_without_tools():
    draft, client = run(
        json.dumps({"explanation": "nothing filled in"}), json.dumps(submission(PAID)), tools=False
    )
    assert isinstance(draft, Draft)
    assert "Fill in collection and pipeline" in client.requests[1][-1].content
    refusal, _ = run(json.dumps({"cannot_answer": "There is no payroll."}), tools=False)
    assert refusal == Refusal(reason="There is no payroll.")


# The whole pipeline


class Source:
    values = SimpleNamespace(first_values=lambda *_: [], distinct_values=lambda *_: ([], 0))
    overlaps = SimpleNamespace(count_overlap=lambda *_: (0, 0))

    def tables(self) -> list[Any]:
        return list(shop_tables())


def ask(
    question: str, *replies: str, result: ReadResult, allowed: frozenset[TableRef] | None = None
) -> tuple[Any, list[GuardedQuery], FakeLLMClient]:
    embedder, store = FakeEmbedder(), SqliteStateStore(None)
    version = ingest(Source(), store, embedder, "shop").version_id
    ran: list[GuardedQuery] = []

    def run_read(guarded: GuardedQuery, _: object) -> ReadResult:
        ran.append(guarded)
        return result

    client = FakeLLMClient(replies)
    glossary = [
        GlossaryTerm(term="wage", definition="", sql_hint="suppliers.wage"),
        GlossaryTerm(term="big order", definition="", sql_hint='orders: {"total": {"$gt": 500}}'),
    ]
    pipeline = Pipeline(
        client,
        Catalog(store.tables(version), store.relationships(version)),
        Retriever(store, version, embedder),
        KnowledgeBase(embedder, glossary, patterns=[], config=KnowledgeConfig(min_term_score=2)),
        SimpleNamespace(run_read=run_read),
        PipelineConfig(tools=False, dialect="mongodb", default_schema="shop"),
        store=store,
    )
    outcome = pipeline.ask(question, Calendar(as_of=date(2026, 8, 24)), allowed_tables=allowed)
    return outcome, ran, client


def test_a_question_from_start_to_finish():
    result = ReadResult(("orders",), [(812,)], False, 1.0)
    answer, ran, client = ask(
        "how many paid orders, and which wage", COMPLETE, json.dumps(submission(PAID)),
        result=result, allowed=frozenset({ORDERS}),
    )  # fmt: skip
    assert isinstance(answer, Answer)
    assert answer.result.rows == [(812,)]
    assert [guarded.language for guarded in ran] == ["mongo_pipeline"]
    sent = "\n".join(message.content for request in client.requests for message in request)
    assert "812" not in sent  # result rows never reach the model
    assert "suppliers" not in sent  # nor does a term about a collection the caller may not see


def test_an_empty_result_is_an_answer_with_a_warning():
    answer, _, _ = ask(
        "how many", COMPLETE, json.dumps(submission(PAID)), result=ReadResult((), [], False, 1.0)
    )
    assert isinstance(answer, Answer)
    assert [warning.check for warning in answer.warnings] == ["empty"]
    assert not isinstance(answer, Clarification)


# Result checks


def warnings(
    *stages: dict[str, Any],
    collection: str = "orders",
    rows: int = 0,
    columns: tuple[str, ...] = ("a",),
    value: object = 1,
    truncated: bool = False,
    distinct: DistinctValues = STATUSES,
) -> list[tuple[str, bool]]:
    guarded = check_shop(collection, *stages).guarded
    assert guarded is not None
    found = check_result(
        guarded,
        ReadResult(columns, [(value,) * len(columns)] * rows, truncated, 1.0),
        row_estimates={ORDERS: 100, TableRef(schema="shop", name="customers"): 10},
        distinct={ORDERS: {"status": distinct, "items[].product_id": distinct}},
        dialect="mongodb",
    )
    return [(warning.check, warning.blocking) for warning in found]


UNSEEN = [("unseen_filter_value", True)]
EMPTY = [("empty", False)]


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        ({"status": "refunded"}, UNSEEN),
        ({"status": {"$in": ["paid", "refunded"]}}, UNSEEN),
        ({"$and": [{"status": {"$eq": "refunded"}}]}, UNSEEN),
        ({"items.product_id": "refunded"}, UNSEEN),
        ({"status": "paid"}, EMPTY),
        ({"status": {"$ne": "refunded"}}, EMPTY),
        ({"status": {"$not": {"$eq": "refunded"}}}, EMPTY),
        ({"$nor": [{"status": "refunded"}]}, EMPTY),
        ({"total": 5}, EMPTY),
    ],
)
def test_values_that_were_never_seen(condition: dict[str, Any], expected: list[Any]):
    assert warnings({"$match": condition}) == expected


def test_only_a_complete_list_of_values_counts_and_only_before_the_fields_change():
    partial = DistinctValues(values=("paid",), complete=False)
    assert warnings({"$match": {"status": "refunded"}}, distinct=partial) == EMPTY
    renamed = {"$project": {"status": {"$toUpper": "$status"}}}
    assert warnings(renamed, {"$match": {"status": "REFUNDED"}}) == EMPTY


def lookup(source: str, local: str, foreign: str) -> dict[str, Any]:
    return {"$lookup": {"from": source, "localField": local, "foreignField": foreign, "as": "x"}}


def test_too_many_rows_after_a_lookup():
    joined = [lookup("customers", "customer_id", "_id"), {"$unwind": "$x"}, {"$sort": {"_id": 1}}]
    assert warnings(*joined, rows=201) == [("row_explosion", True)]
    assert warnings(*joined, rows=200) == []
    # One order rightly gives a row for each of its items.
    assert warnings({"$unwind": "$items"}, {"$sort": {"_id": 1}}, rows=500) == []


def test_cut_off_without_an_order():
    assert warnings(rows=3, truncated=True) == [("truncated_without_order", False)]
    assert warnings({"$sort": {"total": 1}}, rows=3, truncated=True) == []
    assert warnings({"$sortByCount": "$status"}, rows=3, truncated=True) == []


def test_every_average_is_empty():
    group = {"$group": {"_id": "$status", "a": {"$avg": "$total"}}}
    assert warnings(group, rows=2, value=None) == [("null_aggregates", False)]
    assert warnings(group, rows=2, value=None, columns=("b",)) == []
    assert warnings(rows=2, value=None) == []
