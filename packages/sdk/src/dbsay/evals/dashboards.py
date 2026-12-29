"""Score the dashboards planned for a set of requests (LLD 19.4).

    python -m dbsay.evals.dashboards --limit 2 --cache

Every request names figures with a known query. A figure counts as found when one of the planned
charts returns the same values, whatever the chart is called and however it is drawn. The
database has to be ingested first: python -m dbsay.evals.ingest pagila
"""

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path

from dbsay.adapters.base import ReadLimits, ReadResult
from dbsay.adapters.sql.common import run_read
from dbsay.config import BudgetConfig
from dbsay.dashboards import Chart, DashboardPlan, Form
from dbsay.errors import DbSayError, GuardRejected, LLMUnavailable
from dbsay.evals.compare import compare
from dbsay.evals.dataset import load_dashboard_cases
from dbsay.evals.local import REPO_ROOT, connect_postgres, load_llm_config, load_settings
from dbsay.evals.models import DashboardCase, Dataset
from dbsay.evals.ours import ROW_CAP, build_pipeline
from dbsay.evals.runner import git_commit
from dbsay.evals.systems import SystemOptions
from dbsay.guard import check
from dbsay.llm import QuestionBudget
from dbsay.pipeline.orchestrator import PipelineConfig
from dbsay.pipeline.understand import Calendar

REPORTS = REPO_ROOT / "evals" / "reports"

Read = Callable[[str], ReadResult]


@dataclass(frozen=True)
class CaseScore:
    """`failed` are charts whose query didn't run. `error` is set when there was no plan."""

    id: str
    asked: bool
    asked_as_expected: bool
    charts: int = 0
    failed: tuple[str, ...] = ()
    found: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    error: str | None = None


def score_plan(
    case: DashboardCase, charts: Sequence[Chart], read: Read, *, asked: bool
) -> CaseScore:
    """Run the charts and the gold queries, and look for each figure among the charts."""
    results, failed = [], []
    for chart in charts:
        try:
            results.append(read(chart.sql))
        except DbSayError as error:
            failed.append(f"{chart.title}: {error.code}")
    shown = {
        figure.name: any(shows(result, read(figure.sql)) for result in results)
        for figure in case.figures
    }
    return CaseScore(
        id=case.id,
        asked=asked,
        asked_as_expected=asked == case.asks,
        charts=len(charts),
        failed=tuple(failed),
        found=tuple(name for name, present in shown.items() if present),
        missing=tuple(name for name, present in shown.items() if not present),
    )


def shows(result: ReadResult, gold: ReadResult) -> bool:
    """Whether some columns of the result are the gold answer. A chart may hold more figures than
    the one looked for, but not other rows."""
    width = len(gold.columns)
    return any(
        compare(
            gold.rows,
            [[row[index] for index in chosen] for row in result.rows],
            gold_width=width,
            predicted_width=width,
            order_matters=False,
        ).matched
        for chosen in combinations(range(len(result.columns)), width)
    )


def summary(scores: Sequence[CaseScore], model: str) -> str:
    """The scores as Markdown, with the numbers behind every percentage."""
    found = sum(len(score.found) for score in scores)
    figures = found + sum(len(score.missing) for score in scores)
    charts = sum(score.charts for score in scores)
    broken = sum(len(score.failed) for score in scores)
    complete = sum(not score.missing and score.error is None for score in scores)
    asked = sum(score.asked_as_expected for score in scores)
    lines = [
        f"# Dashboards, {datetime.now(UTC):%d %b %Y}, {model}",
        "",
        f"- Figures found: {_share(found, figures)}",
        f"- Requests with every figure: {_share(complete, len(scores))}",
        f"- Charts that ran: {_share(charts - broken, charts)}",
        f"- Asked questions first when expected, and only then: {_share(asked, len(scores))}",
        "",
        "| Request | Charts | Missing | Problems |",
        "| --- | --- | --- | --- |",
    ]
    for score in scores:
        problems = "; ".join((*score.failed, *([score.error] if score.error else [])))
        lines.append(f"| {score.id} | {score.charts} | {', '.join(score.missing)} | {problems} |")
    return "\n".join(lines) + "\n"


def _share(part: int, whole: int) -> str:
    return f"{part / whole:.0%} ({part}/{whole})" if whole else "none"


def _missed(case: DashboardCase, asked: bool, error: str) -> CaseScore:
    names = tuple(figure.name for figure in case.figures)
    return CaseScore(
        id=case.id,
        asked=asked,
        asked_as_expected=asked == case.asks,
        missing=names,
        error=error,
    )


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m dbsay.evals.dashboards", description=__doc__)
    parser.add_argument("--limit", type=int, metavar="N", help="only the first N requests")
    parser.add_argument("--cache", action="store_true", help="reuse LLM replies")
    parser.add_argument("--model", help="instead of the eval model")
    arguments = parser.parse_args()
    dataset = load_dashboard_cases()
    header = dataset.header
    config = PipelineConfig(model=arguments.model, limits=ReadLimits(row_cap=ROW_CAP))
    options = SystemOptions(
        Dataset(header=header, questions=()), model=arguments.model, cache=arguments.cache
    )
    pipeline = build_pipeline(options, config)
    calendar = Calendar(
        as_of=header.as_of, timezone=header.timezone, week_starts=header.week_starts
    )
    settings = load_settings()

    def read(sql: str) -> ReadResult:
        decision = check(sql, pipeline.guard_context)
        if decision.guarded is None:
            raise GuardRejected("; ".join(decision.reasons))
        with connect_postgres(settings, "pagila") as connection:
            return run_read(connection, decision.guarded, ReadLimits(row_cap=ROW_CAP))

    scores = []
    for case in dataset.cases[: arguments.limit]:
        asked = False
        try:
            # No deadline: on the free plan most of the time goes into waiting.
            budget = QuestionBudget(BudgetConfig(question_deadline_s=None))
            plan = pipeline.plan_dashboard(case.request, calendar, budget=budget)
            if isinstance(plan, Form):
                asked = True
                budget = QuestionBudget(BudgetConfig(question_deadline_s=None))
                plan = pipeline.plan_dashboard(
                    case.request, calendar, answers=case.answers, skip_questions=True, budget=budget
                )
            assert isinstance(plan, DashboardPlan)  # noqa: S101 - questions were skipped
        except LLMUnavailable as error:
            sys.stderr.write(f"Stopped, no score: {error.message}\n")
            return 1
        except DbSayError as error:
            scores.append(_missed(case, asked, error.code))
            continue
        scores.append(score_plan(case, plan.charts, read, asked=asked))
    model = arguments.model or load_llm_config().model
    text = summary(scores, model)
    path = _write(scores, text, model)
    sys.stdout.write(f"{text}\nWrote {path}\n")
    return 0


def _write(scores: Sequence[CaseScore], text: str, model: str) -> Path:
    REPORTS.mkdir(parents=True, exist_ok=True)
    path = REPORTS / f"dashboards-{datetime.now(UTC):%Y%m%d-%H%M%S}.json"
    body = {"model": model, "commit": git_commit(), "scores": [asdict(score) for score in scores]}
    path.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
    path.with_suffix(".md").write_text(text, encoding="utf-8")
    return path


if __name__ == "__main__":
    sys.exit(main())
