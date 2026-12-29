"""The gold pipelines for the shop give the answers that plain Python gets from its files."""

import json
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from statistics import fmean
from typing import Any, ClassVar

import pytest
from bson import json_util
from dbsay.adapters.base import ReadLimits, ReadResult
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.evals import ours, run
from dbsay.evals.compare import compare
from dbsay.evals.dataset import load_dataset
from dbsay.evals.local import load_settings, shop_adapter
from dbsay.evals.models import Answer, Ask, Clarification, Outcome, Question
from dbsay.evals.systems import SystemOptions
from dbsay.guard import GuardContext, check
from dbsay.ingestion.pipeline import ingest
from dbsay.llm.base import LLMResponse, Message, ToolCall, ToolSpec
from dbsay.llm.budget import QuestionBudget
from dbsay.pipeline.understand import Verdict
from dbsay.store.sqlite import SqliteStateStore
from pydantic import BaseModel

pytestmark = pytest.mark.integration

FILES = Path(__file__).parents[4] / "infra" / "sample-data" / "shop" / "generated"
DATASET = load_dataset("shop")
WITH_GOLD = [question for question in DATASET.questions if question.gold_sql]
PAID = {"paid", "shipped", "delivered"}

Rows = list[tuple[Any, ...]]
Documents = list[dict[str, Any]]


def rounded(value: Decimal | float, places: int) -> Decimal:
    return Decimal(value).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_EVEN)


def top(rows: Rows, count: int, key: int) -> Rows:
    """The first rows by one column. A tie at the cut would leave two right answers."""
    ordered = sorted(rows, key=lambda row: row[key], reverse=True)
    assert ordered[count - 1][key] != ordered[count][key]
    return ordered[:count]


def placed(order: dict[str, Any]) -> datetime:
    value = order["placed_at"]
    return (
        value if isinstance(value, datetime) else datetime.fromisoformat(value).replace(tzinfo=UTC)
    )


class Shop:
    def __init__(self) -> None:
        options = json_util.JSONOptions(tz_aware=True, tzinfo=UTC)
        for name in (
            "customers", "orders", "page_views", "products",
            "reviews", "stores", "suppliers", "tickets",
        ):  # fmt: skip
            with (FILES / f"{name}.jsonl").open(encoding="utf-8") as lines:
                setattr(self, name, [json_util.loads(line, json_options=options) for line in lines])
        for order in self.orders:
            order["total"] = order["total"].to_decimal()
        for product in self.products:
            product["price"] = product["price"].to_decimal()

    customers: Documents
    orders: Documents
    page_views: Documents
    products: Documents
    reviews: Documents
    stores: Documents
    suppliers: Documents
    tickets: Documents


def answers(shop: Shop) -> dict[str, Rows]:
    products = {product["_id"]: product for product in shop.products}
    customers = {customer["_id"]: customer for customer in shop.customers}
    orders = {order["_id"]: order for order in shop.orders}
    kept = [order for order in shop.orders if order["status"] != "cancelled"]
    paid = [order for order in shop.orders if order["status"] in PAID]

    stock: Counter[str] = Counter()
    prices = defaultdict(list)
    for product in shop.products:
        stock[product["category"]] += sum(v["stock"] for v in product["variants"])
        prices[product["category"]].append(product["price"])

    discounts: defaultdict[str, Decimal] = defaultdict(Decimal)
    spring = 0
    units: Counter[str] = Counter()
    for order in shop.orders:
        codes = set()
        for item in order["items"]:
            for discount in item.get("discounts", []):
                codes.add(discount["code"])
                amount = discount["amount"]
                discounts[discount["code"]] += (
                    amount.to_decimal() if hasattr(amount, "to_decimal") else Decimal(str(amount))
                )
            if order["status"] == "delivered":
                units[products[item["product_id"]]["category"]] += item["quantity"]
        spring += "SPRING" in codes

    by_status = defaultdict(list)
    by_month_2024: defaultdict[int, Decimal] = defaultdict(Decimal)
    for order in shop.orders:
        by_status[order["status"]].append(order)
        if placed(order).year == 2024:
            by_month_2024[placed(order).month] += order["total"]
    running = [
        (month, by_month_2024[month], sum(by_month_2024[m] for m in range(1, month + 1)))
        for month in sorted(by_month_2024)
    ]
    largest = []
    for status, found in by_status.items():
        [(number, total)] = top([(o["number"], o["total"]) for o in found], 1, 1)
        largest.append((status, number, total))

    spent: defaultdict[Any, Decimal] = defaultdict(Decimal)
    for order in kept:
        spent[order["customer_id"]] += order["total"]
    names = {key: customer["name"] for key, customer in customers.items()}
    spenders = [(names[c]["first"], names[c]["last"], total) for c, total in spent.items()]

    ratings = defaultdict(list)
    for review in shop.reviews:
        ratings[products[review["productId"]]["category"]].append(int(review["rating"]))
    durations = defaultdict(list)
    for view in shop.page_views:
        durations[view["meta"]["device"]].append(view["duration_ms"])

    methods = Counter(order["payment"]["method"] for order in shop.orders)
    stores = {store["_id"]: store["name"] for store in shop.stores}
    countries = {supplier["_id"]: supplier["country"] for supplier in shop.suppliers}
    buyers = {order["customer_id"] for order in shop.orders}
    net = sum(order["total"] for order in paid)
    web = sum(order["total"] for order in paid if "store_id" not in order)

    def count(documents: Documents, test: Any) -> Rows:
        return [(sum(1 for document in documents if test(document)),)]

    return {
        "sh-001": count(shop.products, lambda p: p["category"] == "kitchen"),
        "sh-002": [(s["name"],) for s in shop.stores if s["city"] == "Leeds"],
        "sh-003": top([(p["name"], p["price"]) for p in shop.products], 5, 1),
        "sh-004": count(shop.suppliers, lambda s: not s["active"]),
        "sh-005": count(shop.customers, lambda c: c.get("last_login_at") is None),
        "sh-006": [(len(by_status["cancelled"]),)],
        "sh-007": [(s["name"], s["tax_id"]) for s in shop.suppliers if s["country"] == "Japan"],
        "sh-008": count(shop.products, lambda p: p.get("discontinued_at") is not None),
        "sh-009": count(shop.customers, lambda c: c["address"]["country"] == "France"),
        "sh-010": count(shop.customers, lambda c: "vip" in c["tags"]),
        "sh-011": count(shop.customers, lambda c: not c["tags"]),
        "sh-012": count(shop.products, lambda p: len(p["variants"]) == 4),
        "sh-013": list(stock.items()),
        "sh-014": [(spring,)],
        "sh-015": list(discounts.items()),
        "sh-016": [(rounded(fmean(len(t["messages"]) for t in shop.tickets), 2),)],
        "sh-017": [
            (v["sku"],) for p in shop.products for v in p["variants"] if v["stock"] == 0
        ],
        "sh-018": [(c, rounded(sum(found) / len(found), 2)) for c, found in prices.items()],
        "sh-019": list(
            Counter(placed(o).month for o in shop.orders if placed(o).year == 2025).items()
        ),
        "sh-020": top(list(methods.items()), 1, 1),
        "sh-021": [(s, sum(o["total"] for o in found)) for s, found in by_status.items()],
        "sh-022": running,
        "sh-023": [(rounded(methods["card"] / len(shop.orders) * 100, 1),)],
        "sh-024": [(d, rounded(fmean(found) / 1000, 1)) for d, found in durations.items()],
        "sh-025": largest,
        "sh-026": top(spenders, 5, 2),
        "sh-027": list(units.items()),
        "sh-028": list(
            Counter(stores[o["store_id"]] for o in shop.orders if "store_id" in o).items()
        ),
        "sh-029": [(c, rounded(fmean(found), 2)) for c, found in ratings.items()],
        "sh-030": list(Counter(countries[p["supplier_id"]] for p in shop.products).items()),
        "sh-031": count(shop.customers, lambda c: c["_id"] not in buyers),
        "sh-032": count(
            shop.tickets,
            lambda t: "order_id" in t and orders[t["order_id"]]["status"] == "cancelled",
        ),
        "sh-033": [(sum(o["total"] for o in paid if placed(o).year == 2025),)],
        "sh-034": [
            (sum(1 for n in Counter(o["customer_id"] for o in kept).values() if n >= 5),)
        ],
        "sh-035": [(rounded(web / net * 100, 1),)],
        "sh-036": count(shop.products, lambda p: int(str(p["weight"]).split()[0]) > 25),
        "sh-037": count(shop.orders, lambda o: len({i["product_id"] for i in o["items"]}) > 3),
    }  # fmt: skip


@pytest.fixture(scope="module")
def expected() -> dict[str, Rows]:
    return answers(Shop())


@pytest.fixture(scope="module")
def ask_shop() -> Callable[[str], ReadResult]:
    adapter = shop_adapter(load_settings())
    with adapter.source() as source:
        tables = list(source.tables())
    context = GuardContext(
        {table.ref: {c.name: c.data_type for c in table.columns} for table in tables},
        default_schema="shop",
        dialect="mongodb",
    )

    def ask(pipeline: str) -> ReadResult:
        decision = check(pipeline, context)
        assert decision.guarded is not None, decision.reasons
        return adapter.run_read(decision.guarded, ReadLimits(row_cap=1_000))

    return ask


def test_every_question_with_gold_is_checked(expected: dict[str, Rows]):
    assert set(expected) == {question.id for question in WITH_GOLD}


@pytest.mark.parametrize("question", WITH_GOLD, ids=lambda question: question.id)
def test_gold_gives_the_independent_answer(
    question: Question, expected: dict[str, Rows], ask_shop: Callable[[str], ReadResult]
):
    assert question.gold_sql is not None
    result = ask_shop(question.gold_sql)
    rows = expected[question.id]
    outcome = compare(
        rows,
        result.rows,
        gold_width=len(rows[0]),
        predicted_width=len(result.columns),
        order_matters=False,
    )
    assert outcome.matched, outcome.reason


def test_the_runner_scores_pipelines():
    """Right, wrong, refused by the guard, and a question that needed no pipeline."""
    gold = {question.id: question.gold_sql for question in DATASET.questions}
    wrong = {"collection": "stores", "pipeline": [{"$count": "products"}]}
    refused = {"collection": "stores", "pipeline": [{"$out": "copy"}]}
    replies = {"sh-002": json.dumps(wrong), "sh-003": json.dumps(refused)}

    def system(request: Ask) -> Outcome:
        assert request.dialect == "mongodb"
        sql = replies.get(request.id, gold[request.id])
        return Clarification(clarifying_question="Which one?") if sql is None else Answer(sql=sql)

    report = run(system, DATASET, k=0)
    failed = {result.id for result in report.results if not result.passed}
    assert failed == {"sh-002", "sh-003"}


def test_variants_are_refused():
    with pytest.raises(ValueError, match="no variant rules for shop"):
        run(lambda request: Clarification(clarifying_question="?"), DATASET, k=1)


class GoldModel:
    """Answers with the gold pipeline of the question it is asked, and keeps the prompts."""

    identity: ClassVar[dict[str, Any]] = {"model": "gold"}

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def complete(
        self,
        messages: list[Message],
        *,
        budget: QuestionBudget,
        tools: list[ToolSpec] | None = None,
        response_schema: type[BaseModel] | None = None,
        model: str | None = None,
    ) -> LLMResponse:
        text = "\n".join(message.content or "" for message in messages)
        self.prompts.append(text)
        question = next(q for q in DATASET.questions if q.question in messages[-1].content)
        if response_schema is not None:
            verdict = Verdict(status="complete")
            if question.gold_sql is None:
                verdict = Verdict(status="needs_clarification", clarifying_question="Which one?")
            return LLMResponse(text=verdict.model_dump_json(), parsed=verdict)
        query = json.loads(question.gold_sql or "{}")
        arguments = json.dumps({**query, "explanation": "The gold pipeline."})
        call = ToolCall(id="c1", name="submit_pipeline", arguments=arguments)
        return LLMResponse(tool_calls=(call,))


def test_the_whole_pipeline_with_a_scripted_model(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """What a real run does, from the ingested schema to the score, without a real model."""
    model = GoldModel()
    monkeypatch.setattr(ours, "STATE", tmp_path)
    monkeypatch.setattr(ours, "FastEmbedder", FakeEmbedder)
    monkeypatch.setattr(ours, "OpenAICompatClient", lambda config: model)
    monkeypatch.setenv("GROQ_KEY", "test-key-not-real")
    with shop_adapter(load_settings()).source() as source:
        ingest(source, SqliteStateStore(tmp_path / "shop.sqlite"), FakeEmbedder(), "shop")

    system = ours.with_tools(SystemOptions(dataset=DATASET))
    report = run(system.ask, DATASET, k=0, info=system.info)

    assert [(r.id, r.reason) for r in report.results if not r.passed] == []
    assert system.info.prompt_versions["generate_pipeline"] == "v1"
    assert any("aggregation" in prompt for prompt in model.prompts)
