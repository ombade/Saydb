"""The `dbsay` command: init, ingest, ask, trace, and eval run for this repo's datasets.

Needs the cli extra: pip install 'dbsay[cli]'.
"""

import os
import stat
import uuid
from datetime import date
from pathlib import Path
from typing import Annotated, NoReturn

try:
    import typer
except ImportError as error:  # the command is the only thing that imports this module
    raise SystemExit("the dbsay command needs the cli extra: pip install 'dbsay[cli]'") from error

from dbsay.client import DbSay, Result
from dbsay.errors import DbSayError
from dbsay.ingestion.pipeline import Estimate, Progress
from dbsay.observability.trace import format_trace
from dbsay.types import Answer, Clarification, Refusal, SchemaAnswer, WriteProposal

app = typer.Typer(help="Ask your database questions in plain English.", no_args_is_help=True)
eval_app = typer.Typer(help="Score a system on a question set (needs the evals extra).")
app.add_typer(eval_app, name="eval")

MAX_ROWS_SHOWN = 50
TEMPLATE = """\
# dbsay settings. Keep the API key out of this file: set DBSAY_LLM__API_KEY instead.
read_dsn = "{read_dsn}"
{write_line}
[llm]
base_url = "{base_url}"
model = "{model}"
"""

ConfigOption = Annotated[
    Path | None, typer.Option("--config", help="Settings file, by default ./dbsay.toml")
]


@app.command()
def init(
    path: Annotated[Path, typer.Option(help="Where to write the settings")] = Path("dbsay.toml"),
    force: Annotated[bool, typer.Option(help="Replace an existing file")] = False,
) -> None:
    """Write a dbsay.toml from a few questions. The file is readable by you only."""
    if path.exists() and not force:
        raise typer.BadParameter(f"{path} exists; pass --force to replace it")
    read_dsn = typer.prompt("Read-only connection string (select-only role)", hide_input=True)
    write_dsn = typer.prompt(
        "Write connection string, empty for no writes", default="", hide_input=True
    )
    base_url = typer.prompt("Model endpoint (OpenAI-compatible)")
    model = typer.prompt("Model name")
    write_line = f'write_dsn = "{write_dsn}"\n' if write_dsn else ""
    text = TEMPLATE.format(read_dsn=read_dsn, write_line=write_line, base_url=base_url, model=model)
    # Create it private, so the passwords in the connection strings are never world-readable.
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        file.write(text)
    typer.echo(f"Wrote {path}. Set DBSAY_LLM__API_KEY, then run: dbsay ingest")


@app.command()
def ingest(
    config: ConfigOption = None,
    yes: Annotated[bool, typer.Option("--yes", help="Don't ask before model calls")] = False,
) -> None:
    """Read the schema, describe it and index it. Later runs redo only changed tables."""

    def confirm(estimate: Estimate) -> bool:
        typer.echo(f"Estimate: {estimate}")
        return yes or typer.confirm("Describe the tables with the model?", default=True)

    def progress(update: Progress) -> None:
        typer.echo(f"{update.stage}: {update.done}/{update.total} {update.current or ''}")

    with _connect(config) as db:
        status = db.ingest(confirm=confirm, on_progress=progress)
    typer.echo(f"{status.state}: {status.message or status.error or ''}")
    if status.state != "done":
        raise typer.Exit(1)


@app.command()
def ask(
    question: Annotated[str | None, typer.Argument(help="Leave out for a conversation")] = None,
    config: ConfigOption = None,
    as_of: Annotated[str | None, typer.Option(help="The date that counts as today")] = None,
) -> None:
    """Answer one question, or start a conversation that keeps follow-ups in context."""
    today = date.fromisoformat(as_of) if as_of else None
    with _connect(config) as db:
        if question is not None:
            _answer(db, question, None, today)
            return
        conversation = str(uuid.uuid4())
        typer.echo("Ask a question. An empty line ends the conversation.")
        while line := typer.prompt(">", default="", show_default=False).strip():
            _answer(db, line, conversation, today)


@app.command()
def trace(trace_id: str, config: ConfigOption = None) -> None:
    """Show what happened while a question was answered."""
    with _connect(config) as db:
        found = db.trace(trace_id)
    if found is None:
        typer.echo(f"no trace {trace_id}", err=True)
        raise typer.Exit(1)
    typer.echo(format_trace(found))


@eval_app.command("run")
def eval_run(
    dataset: Annotated[str, typer.Option(help="A folder in evals/datasets")],
    model: Annotated[str | None, typer.Option(help="Passed to the system")] = None,
    tools: Annotated[bool, typer.Option("--tools/--no-tools", help="The agent's tools")] = True,
    system: Annotated[
        str | None, typer.Option(help="gold, or package.module:function; overrides --tools")
    ] = None,
    cache: Annotated[bool, typer.Option(help="Reuse stored model replies")] = False,
    k: Annotated[int, typer.Option(help="Number of database variants")] = 3,
    subset: Annotated[
        str | None, typer.Option(help="Only the questions in subsets/<name>.txt, like smoke")
    ] = None,
    limit: Annotated[int | None, typer.Option(help="Only the first N questions")] = None,
) -> None:
    """Run the eval and write its report to evals/reports (LLD 19.3).

    A run without --cache makes real model calls, which cost money.
    """
    from dbsay.errors import LLMUnavailable
    from dbsay.evals.dataset import load_dataset, load_subset
    from dbsay.evals.report import to_markdown, write_report
    from dbsay.evals.runner import run
    from dbsay.evals.systems import SystemOptions, load_system

    name = system or f"dbsay.evals.ours:{'with_tools' if tools else 'without_tools'}"
    try:
        questions = load_subset(dataset, subset) if subset else load_dataset(dataset)
        loaded = load_system(name, SystemOptions(questions, model=model, cache=cache))
        report = run(loaded.ask, questions, k, limit, info=loaded.info, subset=subset)
    except (ValueError, RuntimeError) as error:
        raise typer.BadParameter(str(error)) from error
    except LLMUnavailable as error:
        typer.echo(f"Stopped, no score: {error.message}. {error.hint or ''}", err=True)
        typer.echo("With --cache, the next run starts where this one stopped.", err=True)
        raise typer.Exit(1) from error
    typer.echo(to_markdown(report))
    for path in write_report(report):
        typer.echo(f"Wrote {path}")


def main() -> None:
    """Entry point of the `dbsay` command."""
    app()


def _connect(config: Path | None) -> DbSay:
    try:
        return DbSay.connect(settings_file=config)
    except DbSayError as error:
        _fail(error)


def _answer(db: DbSay, question: str, conversation: str | None, today: date | None) -> None:
    try:
        result = db.ask(question, conversation_id=conversation, as_of=today, caller="cli")
    except DbSayError as error:
        _show_error(error)
        return
    _show(db, result)


def _show(db: DbSay, result: Result) -> None:
    if isinstance(result, Answer):
        _show_answer(result)
    elif isinstance(result, SchemaAnswer):
        typer.echo("\n".join([result.text, *(f"  - {item}" for item in result.follow_ups)]))
    elif isinstance(result, Clarification):
        options = "".join(f"\n  - {option}" for option in result.options)
        typer.echo(f"{result.clarifying_question}{options}")
    elif isinstance(result, Refusal):
        typer.echo(f"Can't answer: {result.reason}")
    else:
        _show_proposal(db, result)
    typer.echo(f"(trace {result.trace_id})")


def _show_answer(answer: Answer) -> None:
    typer.echo(answer.sql)
    typer.echo(answer.explanation)
    for assumption in answer.assumptions:
        typer.echo(f"Assumed: {assumption}")
    typer.echo("\t".join(answer.columns))
    for row in answer.rows[:MAX_ROWS_SHOWN]:
        typer.echo("\t".join("" if value is None else str(value) for value in row))
    hidden = len(answer.rows) - MAX_ROWS_SHOWN
    if hidden > 0:
        typer.echo(f"... and {hidden} more rows")
    if answer.truncated:
        typer.echo("The result was cut at the row limit.")
    for warning in answer.warnings:
        typer.echo(f"Warning: {warning.message}")


def _show_proposal(db: DbSay, proposal: WriteProposal) -> None:
    typer.echo(proposal.sql)
    typer.echo(proposal.explanation)
    typer.echo(f"Changes {proposal.affected_rows} rows. Sample:")
    for row in proposal.sample_rows:
        typer.echo(f"  {row}")
    for effect in (*proposal.cascades, *proposal.triggers):
        typer.echo(f"  also: {effect}")
    if not typer.confirm("Run this change?", default=False):
        db.reject(proposal.write_request_id, rejected_by="cli")
        typer.echo("Rejected; nothing changed.")
        return
    try:
        db.approve(proposal.write_request_id, proposal.sql_hash, approved_by="cli")
        request = db.execute_write(proposal.write_request_id, executed_by="cli")
    except DbSayError as error:
        _show_error(error)
        return
    typer.echo(f"Done: {request.state}")


def _show_error(error: DbSayError) -> None:
    typer.echo(f"{error.code}: {error.message}", err=True)
    if error.hint:
        typer.echo(error.hint, err=True)


def _fail(error: DbSayError) -> NoReturn:
    _show_error(error)
    raise typer.Exit(1)
