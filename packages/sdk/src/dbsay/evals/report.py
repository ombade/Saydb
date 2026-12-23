"""Write a run to evals/reports/ as JSON and as a markdown summary (LLD 19.3).

Neither holds result rows, only row counts and the reason a question failed.
"""

import re
from pathlib import Path

from dbsay.evals.local import REPO_ROOT
from dbsay.evals.models import Metrics, QuestionResult, RunHeader, RunReport, Spread

REPORTS = REPO_ROOT / "evals" / "reports"


def write_report(report: RunReport, directory: Path = REPORTS) -> tuple[Path, Path]:
    """Write <timestamp>_<dataset>[-<subset>]_<model>.json and .md. Return both paths."""
    header = report.header
    model = re.sub(r"[^A-Za-z0-9.-]+", "-", header.system.model or header.system.name).strip("-.")
    dataset = f"{header.dataset}-{header.subset}" if header.subset else header.dataset
    name = f"{header.started_at:%Y%m%dT%H%M%SZ}_{dataset}_{model}"
    directory.mkdir(parents=True, exist_ok=True)
    json_path, markdown_path = directory / f"{name}.json", directory / f"{name}.md"
    json_path.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    markdown_path.write_text(to_markdown(report), encoding="utf-8")
    return json_path, markdown_path


def to_markdown(report: RunReport) -> str:
    sections = [
        f"# Eval: {report.header.dataset}, {report.header.system.name}",
        _header_table(report.header),
        "## Scores",
        _score_table(report.metrics),
        "## By tag",
        _table(
            ("Tag", "Passed", "Of"),
            [(tag, score.passed, score.total) for tag, score in report.metrics.by_tag.items()],
        ),
        "## Cost and latency",
        _usage_table(report.metrics),
        "## Failed questions",
        _failures(report.results),
    ]
    return "\n\n".join(sections) + "\n"


def _header_table(header: RunHeader) -> str:
    prompts = ", ".join(
        f"{name} {version}" for name, version in header.system.prompt_versions.items()
    )
    return _table(
        ("Setting", "Value"),
        [
            ("Date", f"{header.started_at:%Y-%m-%d %H:%M} UTC"),
            ("Git commit", header.git_commit),
            ("Guard version", header.guard_version),
            ("Model", header.system.model or "none"),
            ("Prompt versions", prompts or "none"),
            ("Embedding model", header.system.embedding_model or "none"),
            ("K", header.k),
            ("Variant seed", header.seed),
            ("Questions dated as of", header.as_of),
            ("Subset", header.subset or "all questions"),
            ("Limit", header.limit or "none"),
        ],
    )


def _score_table(metrics: Metrics) -> str:
    return _table(
        ("Metric", "Value"),
        [
            ("Questions", metrics.questions),
            ("Execution accuracy, base and variants", _percent(metrics.execution_accuracy)),
            ("Accuracy on the base data only", _percent(metrics.base_accuracy)),
            ("Clarification recall", _percent(metrics.clarification_recall)),
            ("False-ask rate", _percent(metrics.false_ask_rate)),
            ("Crashes", metrics.crashes),
        ],
    )


def _usage_table(metrics: Metrics) -> str:
    rows: list[tuple[str, Spread | None]] = [
        ("LLM calls", metrics.llm_calls),
        ("Input tokens", metrics.input_tokens),
        ("Output tokens", metrics.output_tokens),
        ("Latency, ms", metrics.latency_ms),
    ]
    return _table(
        ("Per question", "Median", "p90", "Questions with a value"),
        [
            (name, f"{spread.median:,.0f}", f"{spread.p90:,.0f}", spread.count)
            if spread
            else (name, "unknown", "unknown", 0)
            for name, spread in rows
        ],
    )


def _failures(results: tuple[QuestionResult, ...]) -> str:
    failed = [result for result in results if not result.passed]
    if not failed:
        return "None."
    return _table(
        ("Id", "Question", "Outcome", "Reason"),
        [(result.id, result.question, result.outcome, result.reason) for result in failed],
    )


def _percent(rate: float | None) -> str:
    return "no such questions" if rate is None else f"{rate:.1%}"


def _table(heading: tuple[str, ...], rows: list[tuple[object, ...]]) -> str:
    lines = [heading, ("---",) * len(heading), *rows]
    return "\n".join("| " + " | ".join(map(_cell, line)) + " |" for line in lines)


def _cell(value: object) -> str:
    return " ".join(str(value).split()).replace("|", "\\|")
