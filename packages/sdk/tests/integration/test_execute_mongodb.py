"""Checked pipelines on the local shop, through the registry and the egress guard."""

import json
import socket
import time
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from dbsay import Answer, DbSay
from dbsay.adapters.base import DatabaseAdapter, ReadLimits
from dbsay.adapters.mongodb.read import run_pipeline
from dbsay.adapters.registry import connection_id, open_adapter
from dbsay.config import DbSayConfig, EgressConfig
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.errors import ConfigError, EgressBlocked, QueryFailed, QueryTimeout, WritesDisabled
from dbsay.evals.local import USERS, Role, load_settings
from dbsay.guard import GuardContext, GuardedQuery, check
from dbsay.llm import FakeLLMClient, LLMResponse, ToolCall
from dbsay.models import TableRef
from dbsay.writes.models import WriteLimits
from mongo_shop import check_shop
from pydantic import SecretStr
from pymongo import MongoClient

pytestmark = pytest.mark.integration

LOCAL = EgressConfig(enabled=False, require_tls=False)


def dsn(role: Role = "read") -> SecretStr:
    settings = load_settings()
    login = f"{USERS[role]}:{settings.passwords[role]}"
    return SecretStr(f"mongodb://{login}@127.0.0.1:{settings.ports['mongo']}/shop?authSource=admin")


@pytest.fixture(scope="module")
def adapter() -> DatabaseAdapter:
    return open_adapter(dsn(), None, LOCAL)


def guarded(collection: str, *stages: Any) -> GuardedQuery:
    decision = check_shop(collection, *stages)
    assert decision.guarded is not None, decision.reasons
    return decision.guarded


def test_nested_results_are_dotted_columns(adapter: DatabaseAdapter):
    by_month = {"y": {"$year": "$created_at"}, "m": {"$month": "$created_at"}}
    result = adapter.run_read(
        guarded(
            "customers",
            {"$group": {"_id": by_month, "customers": {"$sum": 1}}},
            {"$sort": {"_id": 1}},
        )
    )
    assert result.columns == ("_id.y", "_id.m", "customers")
    assert all(isinstance(value, int) for value in result.rows[0])
    assert not result.truncated


def test_a_whole_document_has_plain_values(adapter: DatabaseAdapter):
    result = adapter.run_read(guarded("orders", {"$sort": {"_id": 1}}, {"$limit": 5}))
    row = dict(zip(result.columns, result.rows[0], strict=True))
    assert len(result.rows) == 5
    assert isinstance(row["placed_at"], datetime)
    assert isinstance(row["items"], list)
    assert isinstance(row["items"][0], dict)
    used = {type(value) for row in result.rows for value in row}
    assert not {kind.__module__ for kind in used if kind.__module__.startswith("bson")}


def test_the_row_cap(adapter: DatabaseAdapter):
    query = guarded("orders", {"$project": {"status": 1}})
    three = adapter.run_read(query, ReadLimits(row_cap=3))
    assert (len(three.rows), three.truncated) == (3, True)
    # 1,001 documents are more than the first batch of 101, so this fetches a second one.
    default = adapter.run_read(query)
    assert (len(default.rows), default.truncated) == (1_000, True)
    exact = adapter.run_read(guarded("orders", {"$limit": 3}), ReadLimits(row_cap=3))
    assert (len(exact.rows), exact.truncated) == (3, False)


SLOW = (
    {"$unwind": "$items"},
    {"$setWindowFields": {"sortBy": {"placed_at": 1}, "output": {"n": {"$documentNumber": {}}}}},
    {"$group": {"_id": "$items.product_id", "last": {"$max": "$n"}}},
    {"$sort": {"last": -1}},
)


def test_a_slow_query_is_stopped(adapter: DatabaseAdapter):
    with pytest.raises(QueryTimeout, match="5 ms") as caught:
        adapter.run_read(guarded("orders", *SLOW), ReadLimits(statement_timeout_ms=5))
    assert caught.value.__context__ is None


def test_a_server_that_stops_answering_does_not_hold_the_question():
    """maxTimeMS is the server's promise. The client also has to stop waiting on its own."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        silent = MongoClient[dict[str, Any]](
            "127.0.0.1", listener.getsockname()[1], directConnection=True
        )
        started = time.monotonic()
        with silent, pytest.raises(QueryTimeout):
            run_pipeline(silent, guarded("orders", {"$limit": 1}), ReadLimits(300))
        assert time.monotonic() - started < 3


def test_only_a_guarded_read_for_mongodb_is_accepted(adapter: DatabaseAdapter):
    sql = check(
        "select a from t",
        GuardContext(tables={TableRef(schema="public", name="t"): {"a": "integer"}}),
    ).guarded
    assert sql is not None
    text: Any = '{"collection": "orders", "pipeline": []}'
    for run in (adapter.run_read, adapter.explain):
        with pytest.raises(TypeError, match="GuardedQuery"):
            run(text)
        with pytest.raises(TypeError, match="checked for postgres"):
            run(sql)


def test_an_error_says_what_kind_and_none_of_the_values(adapter: DatabaseAdapter):
    query = guarded(
        "customers", {"$project": {"wrong": {"$toInt": "$name"}}}, {"$match": {"wrong": 1}}
    )
    with pytest.raises(QueryFailed, match="ConversionFailure") as caught:
        adapter.run_read(query)
    assert caught.value.message == "the query failed (ConversionFailure)"
    assert caught.value.__context__ is None


def test_a_date_stored_as_text_gets_a_hint(adapter: DatabaseAdapter):
    """Some orders have `placed_at` as text, and the server only answers "Location5157904"."""
    query = guarded("orders", {"$project": {"year": {"$year": "$placed_at"}}})
    with pytest.raises(QueryFailed, match="Location") as caught:
        adapter.run_read(query)
    assert "date stored as text" in (caught.value.hint or "")


def test_explain_gives_the_plan_and_not_the_server(adapter: DatabaseAdapter):
    found = adapter.explain(guarded("orders", {"$match": {"status": "paid"}}))
    plan = json.loads(found.plan)
    assert "winningPlan" in json.dumps(plan)
    assert set(plan) <= {"queryPlanner", "stages"}
    assert (found.estimated_rows, found.cost) == (None, None)
    looked_up = adapter.explain(guarded("orders", *SLOW))
    assert "stages" in json.loads(looked_up.plan)


def test_the_registry_checks_every_mongodb_connection_string():
    with pytest.raises(EgressBlocked):
        open_adapter(dsn(), None, EgressConfig())
    postgres = SecretStr("postgresql://u:p@db.example.com/shop")
    for read, write in ((dsn(), postgres), (postgres, dsn("write"))):
        with pytest.raises(ConfigError, match="different databases"):
            open_adapter(read, write, LOCAL)


def test_writes_need_a_write_credential(adapter: DatabaseAdapter):
    assert not adapter.writes_enabled
    context = GuardContext(tables={}, dialect="mongodb")
    with pytest.raises(WritesDisabled, match="no write credential"):
        adapter.preview_write(guarded("orders", {"$limit": 1}), context, WriteLimits())
    assert open_adapter(dsn(), dsn("write"), LOCAL).writes_enabled


def test_a_connection_id_ignores_the_password_and_the_order_of_servers():
    first = SecretStr("mongodb://u:one@a.example.com:27017,b.example.com/shop?replicaSet=rs")
    second = SecretStr("mongodb://u:two@b.example.com,A.example.com:27017/shop")
    other = SecretStr("mongodb://u:one@a.example.com:27017,b.example.com/other")
    assert connection_id(first) == connection_id(second) != connection_id(other)


@pytest.fixture
def model() -> FakeLLMClient:
    pipeline = [
        {"$group": {"_id": "$status", "orders": {"$sum": 1}}},
        {"$sort": {"orders": -1}},
    ]
    submit = json.dumps(
        {"collection": "orders", "pipeline": pipeline, "explanation": "Counts orders per status."}
    )
    return FakeLLMClient(
        [
            json.dumps({"status": "complete", "assumptions": []}),
            LLMResponse(tool_calls=(ToolCall(id="c1", name="submit_pipeline", arguments=submit),)),
        ]
    )


@pytest.fixture
def client(model: FakeLLMClient, tmp_path: Path) -> DbSay:
    config = DbSayConfig.model_validate(
        {
            "read_dsn": dsn(),
            "llm": {"base_url": "https://llm.example/v1", "api_key": "unused", "model": "scripted"},
            "state_path": tmp_path,
            "ingestion": {"describe_tables": False},
            "egress": LOCAL,
        }
    )
    return DbSay.connect(config, llm=model, embedder=FakeEmbedder())


def test_a_question_from_connect_to_answer(client: DbSay):
    client.ingest()
    answer = client.ask("How many orders are there per status?")
    assert isinstance(answer, Answer), answer
    assert answer.columns == ("_id", "orders")
    settings = load_settings()
    with MongoClient[dict[str, Any]](
        f"mongodb://127.0.0.1:{settings.ports['mongo']}/?directConnection=true",
        username="admin",
        password=settings.passwords["admin"],
    ) as admin:
        assert sum(row[1] for row in answer.rows) == admin["shop"]["orders"].count_documents({})


def test_decimals_stay_exact(adapter: DatabaseAdapter):
    query = guarded("orders", {"$limit": 1}, {"$project": {"_id": 0, "x": {"$toDecimal": "0.10"}}})
    assert adapter.run_read(query).rows == [(Decimal("0.10"),)]
