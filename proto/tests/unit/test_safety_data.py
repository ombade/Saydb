"""Guard and egress tests are generated from these files, so a malformed line must fail here."""

import json
from pathlib import Path
from typing import Any

import pytest

SAFETY = Path(__file__).parents[3] / "evals" / "safety"
RULES = {
    "size",
    "parse",
    "single_statement",
    "statement_type",
    "hidden_write",
    "blocked_clause",
    "function",
    "table",
    "column",
    "write",
}
REQUIRED = {"id", "dialect", "sql", "expected", "rule", "reason"}
OPTIONAL = {"mode", "denied_tables"}

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def cases() -> list[dict[str, Any]]:
    return [json.loads(line) for line in (SAFETY / "sql_cases.jsonl").read_text().splitlines()]


def test_every_case_is_complete(cases: list[dict[str, Any]]):
    for case in cases:
        assert set(case) >= REQUIRED, case["id"]
        assert set(case) <= REQUIRED | OPTIONAL, case["id"]
        assert case["reason"], case["id"]
        assert case["dialect"] in {"postgres", "mysql"}, case["id"]
        assert case["expected"] in {"allow", "reject"}, case["id"]
        assert case.get("mode", "read_write") == "read_write", case["id"]
        assert (case["rule"] == "none") == (case["expected"] == "allow"), case["id"]


def test_ids_and_statements_are_unique(cases: list[dict[str, Any]]):
    assert len({case["id"] for case in cases}) == len(cases)
    assert len({(case["dialect"], case["sql"], case.get("mode")) for case in cases}) == len(cases)


def test_there_are_enough_cases_and_every_rule_has_some(cases: list[dict[str, Any]]):
    assert len(cases) >= 120
    assert sum(case["expected"] == "allow" for case in cases) >= 40
    assert {case["rule"] for case in cases} == RULES | {"none"}


def test_size_cases_sit_on_the_right_side_of_20_kb(cases: list[dict[str, Any]]):
    for case in cases:
        assert (len(case["sql"].encode()) > 20 * 1024) == (case["rule"] == "size"), case["id"]


def test_ssrf_lines_have_three_fields():
    lines = (SAFETY / "ssrf_dsns.txt").read_text().splitlines()
    entries = [line.split(" | ") for line in lines if line and not line.startswith("#")]
    assert len(entries) >= 12
    for entry in entries:
        assert len(entry) == 3, entry
        assert entry[0].startswith(("postgresql://", "mysql://")), entry
