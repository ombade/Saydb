"""The eval sets have to keep the mix in LLD 19.1, or scores from two runs don't compare."""

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from dbsay.evals.dataset import (
    load_dataset,
    load_glossary,
    load_subset,
    load_verified_queries,
    load_write_cases,
)

QUESTIONS = Path(__file__).parents[4] / "evals" / "datasets" / "pagila" / "questions.jsonl"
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


def test_shop_mix():
    questions = load_dataset("shop").questions
    assert Counter(question.tags[0] for question in questions) == {
        "single_collection": 9,
        "array": 8,
        "lookup": 7,
        "aggregate": 6,
        "window": 2,
        "glossary": 3,
        "tricky": 2,
        "incomplete": 3,
    }
    assert {question.dialect for question in questions} == {"mongodb"}
    for question in questions:
        if question.gold_sql:
            joined = '"$lookup"' in question.gold_sql
            assert joined == (len(question.expected_tables) > 1), question.id


def test_shop_glossary_gives_valid_json():
    """Its hints name the collection first, which must not end up in the pipeline."""
    for term in load_glossary("shop"):
        query = json.loads(term.example_sql())
        assert term.sql_hint.startswith(f"{query['collection']}: ")
        assert query["pipeline"][0]["$match"] == json.loads(term.sql_hint.partition(": ")[2])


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


@pytest.mark.parametrize(("name", "fewest"), [("pagila", 8), ("shop", 3)])
def test_glossary_has_every_term_the_questions_use(name: str, fewest: int):
    terms = load_glossary(name)
    assert fewest <= len(terms) <= 12
    names = [name.lower() for term in terms for name in (term.term, *term.synonyms)]
    assert len(names) == len(set(names))
    used = {term for question in load_dataset(name).questions for term in question.glossary}
    assert used <= {term.term for term in terms}


@pytest.mark.parametrize(
    ("seeded", "count", "datasets"),
    [("pagila", 10, ("pagila", "sakila", "scale")), ("shop", 4, ("shop",))],
)
def test_verified_queries_are_not_eval_questions(
    seeded: str, count: int, datasets: tuple[str, ...]
):
    """Compares words only. P1-15 compares the embeddings."""

    def words(text: str) -> set[str]:
        return set(re.findall(r"[a-z0-9]+", text.lower()))

    queries = load_verified_queries(seeded)
    assert len(queries) == count
    for name in datasets:
        for question in load_dataset(name).questions:
            for query in queries:
                ours, theirs = words(query.question), words(question.question)
                overlap = len(ours & theirs) / len(ours | theirs)
                assert overlap < 0.5, (query.id, question.id)
                assert query.sql != question.gold_sql


@pytest.mark.parametrize(
    ("changes", "message"),
    [({"wrapper": "select 1"}, "entry 1.*no {hint}"), ({"hint": "x"}, "entry 1")],
)
def test_bad_glossary_entry_says_where(tmp_path: Path, changes: dict[str, str], message: str):
    entry = load_glossary("pagila")[0].model_dump(mode="json")
    (tmp_path / "small").mkdir()
    # JSON is YAML too
    text = json.dumps([{**entry, **changes}])
    (tmp_path / "small" / "glossary.yaml").write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=re.compile(message, re.DOTALL)):
        load_glossary("small", tmp_path)


def test_glossary_and_verified_queries_are_optional():
    assert load_glossary("scale") == ()
    assert load_verified_queries("scale") == ()


def test_smoke_subset_fits_a_free_day_and_keeps_the_mix():
    dataset = load_subset("pagila", "smoke")
    expects = Counter(question.expect for question in dataset.questions)
    tags = {tag for question in dataset.questions for tag in question.tags}
    assert len(dataset.questions) == 15
    assert expects["clarification"] >= 2
    assert {"join", "window", "glossary", "single_table"} <= tags
    assert dataset.header == load_dataset("pagila").header


def _subset_folder(tmp_path: Path, subset: str) -> Path:
    folder = tmp_path / "pagila"
    (folder / "subsets").mkdir(parents=True)
    folder.joinpath("questions.jsonl").write_text(QUESTIONS.read_text(encoding="utf-8"))
    folder.joinpath("subsets", "trial.txt").write_text(subset, encoding="utf-8")
    return tmp_path


def test_subset_keeps_the_file_order_and_skips_comments(tmp_path: Path):
    root = _subset_folder(tmp_path, "# why these\npg-017\n\npg-002  # inline note\n")
    dataset = load_subset("pagila", "trial", root)
    assert [question.id for question in dataset.questions] == ["pg-017", "pg-002"]


@pytest.mark.parametrize(
    ("subset", "message"),
    [
        ("pg-001\npg-999\n", "pg-999"),
        ("pg-001\npg-001\n", "twice"),
        ("# nothing\n", "no question ids"),
    ],
)
def test_bad_subset_says_what_is_wrong(tmp_path: Path, subset: str, message: str):
    root = _subset_folder(tmp_path, subset)
    with pytest.raises(ValueError, match=message):
        load_subset("pagila", "trial", root)


def test_missing_subset(tmp_path: Path):
    root = _subset_folder(tmp_path, "pg-001\n")
    with pytest.raises(ValueError, match="no subset 'other'"):
        load_subset("pagila", "other", root)
