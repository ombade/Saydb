"""How often search finds the tables a question needs (LLD 19.2)."""

from collections.abc import Sequence
from dataclasses import dataclass
from statistics import mean

from dbsay.retrieval.hybrid import Retriever

from proto.evals.models import Question


@dataclass(frozen=True)
class QuestionRecall:
    id: str
    expected: frozenset[str]
    missing: frozenset[str]  # not among the tables the search found
    missing_with_bridges: frozenset[str]
    bridges: int


@dataclass(frozen=True)
class RecallReport:
    """`complete` is the share of questions with every table they need. Half of them is a miss."""

    questions: tuple[QuestionRecall, ...]

    @property
    def complete(self) -> float:
        return mean(not question.missing for question in self.questions)

    @property
    def complete_with_bridges(self) -> float:
        return mean(not question.missing_with_bridges for question in self.questions)

    @property
    def per_table(self) -> float:
        return _found([question.missing for question in self.questions], self.questions)

    @property
    def per_table_with_bridges(self) -> float:
        return _found(
            [question.missing_with_bridges for question in self.questions], self.questions
        )

    @property
    def mean_bridges(self) -> float:
        return mean(question.bridges for question in self.questions)


def measure_recall(retriever: Retriever, questions: Sequence[Question]) -> RecallReport:
    """Search for every question that has gold SQL, and compare with the tables that SQL uses."""
    results = []
    for question in questions:
        if question.expect != "answer":
            continue
        expected = frozenset(question.expected_tables)
        found = retriever.retrieve(question.question)
        seeds = {str(table.ref) for table in found.seeds}
        results.append(
            QuestionRecall(
                id=question.id,
                expected=expected,
                missing=expected - seeds,
                missing_with_bridges=expected - {str(table.ref) for table in found.tables},
                bridges=len(found.bridges),
            )
        )
    if not results:
        raise ValueError("no question has an answer to compare with")
    return RecallReport(tuple(results))


def _found(missing: list[frozenset[str]], questions: Sequence[QuestionRecall]) -> float:
    expected = sum(len(question.expected) for question in questions)
    return 1 - sum(map(len, missing)) / expected
