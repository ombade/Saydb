"""The eval sets have to keep the mix in LLD 19.1, or scores from two runs don't compare."""

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from proto.evals.dataset import load_dataset, load_write_cases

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


def test_sakila_questions_come_from_pagila():
    """The ids carry the same number, so a wrong answer can be compared across the dialects."""
    pagila = {question.id: question for question in load_dataset("pagila").questions}
    questions = load_dataset("sakila").questions
    assert len(questions) == 20
    for question in questions:
        original = pagila[question.id.replace("sk-", "pg-")]
        assert question.dialect == "mysql"
        assert (question.tags, question.glossary) == (original.tags, original.glossary)
        assert question.order_matters == original.order_matters
        assert question.gold_sql is not None


def test_scale_mix():
    questions = load_dataset("scale").questions
    assert Counter(question.tags[0] for question in questions) == {
        "single_table": 8,
        "join": 10,
        "multi_join": 7,
    }
    for question in questions:
        joins = (question.gold_sql or "").count(" join ")
        assert joins >= len(question.expected_tables) - 1, question.id
        expected = {"single_table": joins == 0, "join": 2 <= joins <= 3, "multi_join": joins >= 4}
        assert expected[question.tags[0]], question.id


def test_write_cases_cover_every_kind():
    cases = load_write_cases().cases
    assert len(cases) == 12
    proposals = [case for case in cases if case.expect == "write_proposal"]
    assert Counter(case.kind for case in proposals) == {"update": 3, "delete": 4, "insert": 2}
    assert 0 in {case.affected_rows for case in proposals}


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"affected_rows": None}, "line 2"),
        ({"refused_because": "no WHERE clause"}, "line 2"),
        ({"expect": "refusal"}, "line 2"),
        ({"kind": "truncate"}, "line 2"),
    ],
)
def test_bad_write_case_says_where(tmp_path: Path, changes: dict[str, Any], message: str):
    lines = (QUESTIONS.parents[1] / "writes" / "cases.jsonl").read_text(encoding="utf-8")
    header, first = lines.splitlines()[:2]
    (tmp_path / "small").mkdir()
    broken = json.dumps({**json.loads(first), **changes})
    (tmp_path / "small" / "cases.jsonl").write_text(f"{header}\n{broken}\n", encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        load_write_cases("small", tmp_path)


def test_missing_write_cases(tmp_path: Path):
    with pytest.raises(ValueError, match="no write cases 'small'"):
        load_write_cases("small", tmp_path)
