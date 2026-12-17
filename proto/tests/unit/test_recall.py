from types import SimpleNamespace
from typing import Any

import pytest
from proto.evals.dataset import load_dataset
from proto.evals.recall import measure_recall
from proto.guard.models import TableRef

pytestmark = pytest.mark.unit


class FixedSearch:
    """Finds the same seeds and bridges for every question."""

    def __init__(self, seeds: list[str], bridges: list[str]) -> None:
        self._seeds, self._bridges = (
            [SimpleNamespace(ref=TableRef(schema="public", name=name)) for name in names]
            for names in (seeds, bridges)
        )

    def retrieve(self, question: str) -> Any:
        return SimpleNamespace(
            seeds=self._seeds, bridges=self._bridges, tables=self._seeds + self._bridges
        )


def test_one_missing_table_makes_the_question_a_miss():
    template = load_dataset("scale").questions[0]
    questions = [
        template.model_copy(update={"id": "a", "expected_tables": ("public.film",)}),
        template.model_copy(
            update={"id": "b", "expected_tables": ("public.film", "public.inventory")}
        ),
        template.model_copy(update={"id": "c", "expect": "clarification", "gold_sql": None}),
    ]
    search: Any = FixedSearch(["film"], ["inventory"])
    report = measure_recall(search, questions)
    assert [question.id for question in report.questions] == ["a", "b"]
    assert (report.complete, report.complete_with_bridges) == (0.5, 1)
    assert report.per_table == pytest.approx(2 / 3)
    assert (report.per_table_with_bridges, report.mean_bridges) == (1, 1)


def test_needs_a_question_with_an_answer():
    search: Any = FixedSearch([], [])
    with pytest.raises(ValueError, match="no question"):
        measure_recall(search, [])
