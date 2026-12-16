"""The Pagila eval set has to keep the mix in LLD 19.1, or scores from two runs don't compare."""

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

QUESTIONS = Path(__file__).parents[3] / "evals" / "datasets" / "pagila" / "questions.jsonl"
KEYS = {
    "id",
    "db",
    "dialect",
    "question",
    "gold_sql",
    "expected_tables",
    "tags",
    "expect",
    "order_matters",
    "glossary",
    "notes",
}

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def lines() -> list[dict[str, Any]]:
    return [json.loads(line) for line in QUESTIONS.read_text(encoding="utf-8").splitlines()]


def test_header_fixes_the_date(lines: list[dict[str, Any]]):
    assert lines[0]["as_of"] == "2022-08-24"


def test_mix_matches_the_design(lines: list[dict[str, Any]]):
    groups = Counter(question["tags"][0] for question in lines[1:])
    aggregate_or_window = groups.pop("aggregate") + groups.pop("window")
    assert aggregate_or_window == 12
    assert groups == {"single_table": 15, "join": 15, "glossary": 8, "incomplete": 6, "tricky": 4}


def test_every_question_is_complete(lines: list[dict[str, Any]]):
    questions = lines[1:]
    assert len({question["id"] for question in questions}) == 60
    for question in questions:
        assert set(question) == KEYS, question["id"]
        assert (question["gold_sql"] is None) == (question["expect"] == "clarification")
        assert bool(question["glossary"]) == ("glossary" in question["tags"]), question["id"]
