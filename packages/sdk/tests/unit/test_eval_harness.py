"""The parts of the eval harness that need no database."""

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from dbsay.evals.dataset import load_dataset
from dbsay.evals.metrics import summarise
from dbsay.evals.models import (
    Answer,
    Ask,
    Clarification,
    Dataset,
    QuestionResult,
    RunHeader,
    RunReport,
    SchemaCheck,
    SystemInfo,
    Usage,
)
from dbsay.evals.report import write_report
from dbsay.evals.runner import move_to_schema, to_request
from dbsay.evals.systems import SystemOptions, load_system
from dbsay.evals.variants import variant_names

pytestmark = pytest.mark.unit

HEADER = {
    "dataset": "small",
    "db": "pagila",
    "as_of": "2022-08-24",
    "timezone": "UTC",
    "week_starts": "monday",
}
QUESTION = {
    "id": "pg-001",
    "db": "pagila",
    "dialect": "postgres",
    "question": "How many films do we have?",
    "gold_sql": "select count(*) from film",
    "expected_tables": ["public.film"],
    "tags": ["single_table"],
    "expect": "answer",
    "order_matters": False,
    "glossary": [],
    "notes": "",
}


def write_dataset(root: Path, *lines: dict[str, object]) -> Path:
    (root / "small").mkdir()
    text = "\n".join(json.dumps(line) for line in lines)
    (root / "small" / "questions.jsonl").write_text(text, encoding="utf-8")
    return root


def result(number: int, *, asked: bool = False, passed: bool = True, **fields: object):
    values: dict[str, object] = {
        "id": f"pg-{number:03}",
        "question": "How many | films?",
        "tags": ("join",),
        "expect": "answer",
        "outcome": "clarification" if asked else "answer",
        "passed": passed,
        **fields,
    }
    return QuestionResult.model_validate(values)


def test_pagila_loads():
    dataset = load_dataset("pagila")
    assert dataset.header.as_of == date(2022, 8, 24)
    assert len(dataset.questions) == 60


@pytest.mark.parametrize(
    ("lines", "message"),
    [
        ([HEADER, {**QUESTION, "gold_sql": None}], "line 2"),
        ([HEADER, QUESTION, {**QUESTION, "id": "pg-002", "expect": "guess"}], "line 3"),
        ([HEADER, QUESTION, QUESTION], "pg-001 is used twice"),
        ([HEADER, {**QUESTION, "db": "scale"}], "is for scale"),
        ([QUESTION], "line 1"),
    ],
)
def test_bad_dataset_says_where(tmp_path: Path, lines: list[dict[str, object]], message: str):
    with pytest.raises(ValueError, match=message):
        load_dataset("small", write_dataset(tmp_path, *lines))


def test_missing_dataset(tmp_path: Path):
    with pytest.raises(ValueError, match="no dataset 'small'"):
        load_dataset("small", tmp_path)


def test_metrics():
    base, variant = "public", "variant_1"
    results = [
        result(1, checks=(SchemaCheck(schema_name=base, matched=True),)),
        result(
            2,
            passed=False,
            checks=(
                SchemaCheck(schema_name=base, matched=True),
                SchemaCheck(schema_name=variant, matched=False),
            ),
        ),
        result(3, asked=True, passed=False),
        result(4, passed=False, outcome="crash"),
        result(5, asked=True, expect="clarification", tags=("incomplete",)),
        result(6, passed=False, expect="clarification", tags=("incomplete",)),
    ]
    metrics = summarise(results)
    assert metrics.execution_accuracy == 1 / 4
    assert metrics.base_accuracy == 2 / 4
    assert metrics.false_ask_rate == 1 / 4
    assert metrics.clarification_recall == 1 / 2
    assert metrics.crashes == 1
    assert {tag: (s.passed, s.total) for tag, s in metrics.by_tag.items()} == {
        "join": (1, 4),
        "incomplete": (1, 2),
    }
    assert metrics.llm_calls is None


def test_median_and_p90_skip_questions_without_a_value():
    results = [result(n, usage=Usage(latency_ms=n * 100, llm_calls=2)) for n in range(1, 11)]
    metrics = summarise([*results, result(11)])
    assert metrics.latency_ms is not None
    assert metrics.latency_ms.model_dump() == {"count": 10, "median": 550, "p90": 900}
    assert metrics.clarification_recall is None


def test_gold_system_asks_where_the_dataset_has_no_sql():
    dataset = load_dataset("pagila")
    system = load_system("gold", SystemOptions(dataset))
    outcomes = [system.ask(question_to_ask(dataset, number)) for number in (0, 50)]
    assert outcomes[0] == Answer(sql="select count(*) from film")
    assert isinstance(outcomes[1], Clarification)


def question_to_ask(dataset: Dataset, number: int) -> Ask:
    return to_request(dataset.header, dataset.questions[number])


def test_system_never_sees_the_gold_answer():
    dataset = load_dataset("pagila")
    request = question_to_ask(dataset, 0)
    assert set(type(request).model_fields) == {
        "id",
        "question",
        "db",
        "dialect",
        "as_of",
        "timezone",
        "week_starts",
    }


def test_system_from_a_module():
    options = SystemOptions(load_dataset("pagila"))
    assert load_system("dbsay.evals.systems:gold_system", options).info.name == "gold"
    for name in ("baseline", "dbsay.evals.systems:nothing", "nowhere.nothing:system"):
        with pytest.raises(ValueError, match=name):
            load_system(name, options)


def test_schema_name_is_replaced_but_not_removed():
    """Removing it would make the second `public.customer` mean the CTE."""
    moved = move_to_schema(
        "with customer as (select * from public.customer where active = 1) "
        "select count(*) from customer join PUBLIC.payment on true where public.payment.amount > 1",
        "variant_1",
    )
    assert "public" not in moved.lower()
    assert moved.count("variant_1.customer") == 1
    assert moved.count("variant_1.payment") == 2
    assert move_to_schema("select 'public.x' from sandbox.rental", "variant_1") == (
        "SELECT 'public.x' FROM sandbox.rental"
    )
    assert move_to_schema("select 'G'::public.mpaa_rating, 'G'::mpaa_rating", "variant_1") == (
        "SELECT CAST('G' AS variant_1.mpaa_rating), CAST('G' AS mpaa_rating)"
    )
    assert move_to_schema("select from where (", "variant_1") == "select from where ("


@pytest.mark.parametrize("prefix", ["", "Variant", "a b", 'x"; drop schema public; --', "1a"])
def test_variant_prefix_must_be_a_plain_name(prefix: str):
    with pytest.raises(ValueError, match="prefix"):
        variant_names(1, prefix)


def test_report_files(tmp_path: Path):
    results = (result(1), result(2, passed=False, reason="variant_1: 2 rows, expected 3"))
    report = RunReport(
        header=RunHeader(
            dataset="pagila",
            as_of=date(2022, 8, 24),
            started_at=datetime(2026, 12, 16, 9, 30, tzinfo=UTC),
            git_commit="abc123",
            guard_version="0.1.0",
            system=SystemInfo(
                name="baseline",
                model="vendor/model:large",
                prompt_versions={"generate": "v3"},
                embedding_model="bge-small",
            ),
            k=3,
            seed=1,
            limit=None,
        ),
        metrics=summarise(results),
        results=results,
    )
    json_path, markdown_path = write_report(report, tmp_path)
    assert json_path.name == "20261216T093000Z_pagila_vendor-model-large.json"
    assert RunReport.model_validate_json(json_path.read_text()) == report
    text = markdown_path.read_text()
    for expected in (
        "| Git commit | abc123 |",
        "| Guard version | 0.1.0 |",
        "| Model | vendor/model:large |",
        "| Prompt versions | generate v3 |",
        "| Embedding model | bge-small |",
        "| K | 3 |",
        "| Date | 2026-12-16 09:30 UTC |",
        "| Execution accuracy, base and variants | 50.0% |",
        "| pg-002 | How many \\| films? | answer | variant_1: 2 rows, expected 3 |",
    ):
        assert expected in text


def test_subset_run_is_named_and_labelled(tmp_path: Path):
    results = (result(1),)
    header = RunHeader(
        dataset="pagila",
        as_of=date(2022, 8, 24),
        started_at=datetime(2026, 12, 22, 10, 0, tzinfo=UTC),
        git_commit="abc123",
        guard_version="0.3.0",
        system=SystemInfo(name="pipeline, tools on", model="openai/gpt-oss-120b"),
        k=3,
        seed=1,
        limit=None,
        subset="smoke",
    )
    report = RunReport(header=header, metrics=summarise(results), results=results)
    json_path, markdown_path = write_report(report, tmp_path)
    assert json_path.name == "20261222T100000Z_pagila-smoke_openai-gpt-oss-120b.json"
    assert "| Subset | smoke |" in markdown_path.read_text()
