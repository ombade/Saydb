"""Turn per-question results into the numbers of LLD 19.2."""

import math
from collections.abc import Iterable, Sequence
from statistics import median

from dbsay.evals.models import Metrics, QuestionResult, Spread, TagScore


def summarise(results: Sequence[QuestionResult]) -> Metrics:
    """A question that expects an answer but got an error, a crash or a question back has failed."""
    answers = [result for result in results if result.expect == "answer"]
    clarifications = [result for result in results if result.expect == "clarification"]
    by_tag: dict[str, TagScore] = {}
    for tag in sorted({tag for result in results for tag in result.tags}):
        tagged = [result for result in results if tag in result.tags]
        by_tag[tag] = TagScore(passed=sum(result.passed for result in tagged), total=len(tagged))
    return Metrics(
        questions=len(results),
        execution_accuracy=_rate(result.passed for result in answers),
        base_accuracy=_rate(bool(r.checks) and r.checks[0].matched for r in answers),
        clarification_recall=_rate(r.outcome == "clarification" for r in clarifications),
        false_ask_rate=_rate(result.outcome == "clarification" for result in answers),
        crashes=sum(result.outcome == "crash" for result in results),
        by_tag=by_tag,
        llm_calls=_spread(result.usage.llm_calls for result in results),
        input_tokens=_spread(result.usage.input_tokens for result in results),
        output_tokens=_spread(result.usage.output_tokens for result in results),
        latency_ms=_spread(result.usage.latency_ms for result in results),
    )


def _rate(outcomes: Iterable[bool]) -> float | None:
    values = list(outcomes)
    return sum(values) / len(values) if values else None


def _spread(values: Iterable[float | None]) -> Spread | None:
    """The 90th percentile is the nearest rank, so it is a value that occurred."""
    known = sorted(value for value in values if value is not None)
    if not known:
        return None
    return Spread(
        count=len(known), median=median(known), p90=known[math.ceil(0.9 * len(known)) - 1]
    )
