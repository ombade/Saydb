"""The shop's collections, as ingestion found them (test_the_fixture_is_current checks that)."""

import json
from functools import cache
from pathlib import Path
from typing import Any, Literal

from dbsay.guard import GuardContext, GuardDecision, check
from dbsay.guard.fanout import KeyFacts
from dbsay.models import RawTable

FIXTURE = Path(__file__).parent / "fixtures" / "shop_schema.json"
SAFETY = Path(__file__).parents[3] / "evals" / "safety"


@cache
def shop_tables() -> tuple[RawTable, ...]:
    return tuple(RawTable.model_validate(each) for each in json.loads(FIXTURE.read_text()))


@cache
def shop_context(
    denied: tuple[str, ...] = (),
    row_cap: int = 1_000,
    mode: Literal["read_only", "read_write"] = "read_only",
) -> GuardContext:
    tables = shop_tables()
    return GuardContext(
        tables={
            table.ref: {column.name: column.data_type for column in table.columns}
            for table in tables
        },
        allowed_tables=frozenset(table.ref for table in tables if table.ref.name not in denied),
        default_schema="shop",
        row_cap=row_cap,
        dialect="mongodb",
        mode=mode,
        primary_keys={table.ref: table.primary_key for table in tables},
        key_facts=KeyFacts.from_tables(tables),
    )


def check_shop(collection: str, *stages: Any, context: GuardContext | None = None) -> GuardDecision:
    query = {"collection": collection, "pipeline": list(stages)}
    return check(json.dumps(query), context or shop_context())


def read_cases(file: str = "mongo_cases.jsonl") -> list[dict[str, Any]]:
    return [json.loads(line) for line in (SAFETY / file).read_text().splitlines()]


def check_case(case: dict[str, Any]) -> GuardDecision:
    query = case["query"]
    text = query if isinstance(query, str) else json.dumps(query)
    denied = tuple(case.get("denied_collections", ()))
    return check(text, shop_context(denied, mode=case.get("mode", "read_only")))
