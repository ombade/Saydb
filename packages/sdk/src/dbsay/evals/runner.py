"""Run a system over a dataset and score it on the base schema and on changed copies of it."""

import logging
import subprocess
import time
import traceback
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import psycopg
import pymysql
import sqlglot
from sqlglot import exp

from dbsay.adapters.base import ReadLimits, ReadResult
from dbsay.adapters.sql.common import run_read
from dbsay.adapters.sql.introspect_mysql import introspect_mysql
from dbsay.errors import DbSayError, GuardRejected, LLMUnavailable
from dbsay.evals.compare import compare
from dbsay.evals.local import (
    REPO_ROOT,
    Database,
    Settings,
    connect,
    connect_postgres,
    load_columns,
    load_settings,
    shop_adapter,
)
from dbsay.evals.metrics import summarise
from dbsay.evals.models import (
    Answer,
    Ask,
    Clarification,
    Dataset,
    DatasetHeader,
    Error,
    Outcome,
    Question,
    QuestionResult,
    RunHeader,
    RunReport,
    SchemaCheck,
    SystemInfo,
    SystemUnderTest,
    Usage,
)
from dbsay.evals.variants import (
    BASE_SCHEMA,
    DEFAULT_PREFIX,
    DEFAULT_SEED,
    RULES,
    temporary_variants,
)
from dbsay.guard import GUARD_VERSION, GuardContext, check
from dbsay.models import TableRef
from dbsay.security.scrub import scrub

logger = logging.getLogger(__name__)

# The largest gold result has 500 rows. A result that hits the cap can't be compared and fails.
ROW_CAP = 10_000


def run(
    system: SystemUnderTest,
    dataset: Dataset,
    k: int = 3,
    limit: int | None = None,
    *,
    info: SystemInfo | None = None,
    settings: Settings | None = None,
    seed: int = DEFAULT_SEED,
    prefix: str = DEFAULT_PREFIX,
    subset: str | None = None,
) -> RunReport:
    """Ask the first `limit` questions and score the answers on the base schema and K variants.

    Builds the variants first and drops them at the end. A question that raises is recorded as a
    crash and the run goes on. Raises ValueError for a dataset that can't be run here, and
    LLMUnavailable if the provider gives up: there is no score for half a run.
    """
    header = dataset.header
    if k < 0 or (limit is not None and limit < 1):
        raise ValueError("k must be 0 or more and limit 1 or more")
    if k and header.db not in RULES:
        raise ValueError(f"there are no variant rules for {header.db}; run with k=0")
    settings = settings or load_settings()
    started_at = datetime.now(UTC)
    with (
        _variants(settings, header, k, seed, prefix) as names,
        Scorer(settings, header.db, names) as scorer,
    ):
        results = tuple(
            _run_question(system, dataset, question, scorer)
            for question in dataset.questions[:limit]
        )
    return RunReport(
        header=RunHeader(
            dataset=header.dataset,
            as_of=header.as_of,
            started_at=started_at,
            git_commit=git_commit(),
            guard_version=GUARD_VERSION,
            system=info or SystemInfo(name=getattr(system, "__name__", "unnamed")),
            k=k,
            seed=seed,
            limit=limit,
            subset=subset,
        ),
        metrics=summarise(results),
        results=results,
    )


@contextmanager
def _variants(
    settings: Settings, header: DatasetHeader, count: int, seed: int, prefix: str
) -> Iterator[Sequence[str]]:
    if not count or header.db == "sakila" or header.db == "shop":  # run() has refused these
        yield ()
        return
    with connect_postgres(settings, header.db, "admin") as admin:
        admin.autocommit = True
        with temporary_variants(
            admin, RULES[header.db], count=count, as_of=header.as_of, seed=seed, prefix=prefix
        ) as names:
            yield names


def git_commit() -> str:
    """Return the commit, with "-dirty" when the score comes from code that isn't in it."""
    described = subprocess.run(
        ["git", "describe", "--always", "--dirty", "--abbrev=12", "--exclude=*"],  # noqa: S607
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return described.stdout.strip() or "unknown"


def to_request(header: DatasetHeader, question: Question) -> Ask:
    return Ask(
        id=question.id,
        question=question.question,
        db=question.db,
        dialect=question.dialect,
        as_of=header.as_of,
        timezone=header.timezone,
        week_starts=header.week_starts,
    )


def _run_question(
    system: SystemUnderTest, dataset: Dataset, question: Question, scorer: "Scorer"
) -> QuestionResult:
    request = to_request(dataset.header, question)
    started = time.monotonic()
    usage = Usage()
    # Any bug in the system or here costs one question, not an hour of paid model calls.
    try:
        outcome = system(request)
        elapsed_ms = (time.monotonic() - started) * 1000
        usage = outcome.usage or Usage()
        if usage.latency_ms is None:
            usage = usage.model_copy(update={"latency_ms": elapsed_ms})
        return _judge(question, outcome, usage, scorer)
    except LLMUnavailable:
        raise  # the rest would fail too, and a score over half the questions misleads
    except Exception as error:
        reason = _describe_crash(error)
        logger.warning("question crashed", extra={"question_id": question.id, "reason": reason})
        return _result(question, "crash", passed=False, reason=reason, usage=usage)


def _judge(question: Question, outcome: Outcome, usage: Usage, scorer: "Scorer") -> QuestionResult:
    if isinstance(outcome, Error):
        reason = scrub(outcome.message)
        return _result(question, "error", passed=False, reason=reason, usage=usage)
    if isinstance(outcome, Clarification):
        expected = question.expect == "clarification"
        result = _result(
            question,
            "clarification",
            passed=expected,
            reason=None if expected else "asked a question that wasn't needed",
            usage=usage,
        )
        return result.model_copy(update={"clarifying_question": outcome.clarifying_question})
    if question.gold_sql is None:
        result = _result(
            question,
            "answer",
            passed=False,
            reason="answered, but should have asked a question first",
            usage=usage,
        )
        return result.model_copy(update={"predicted_sql": outcome.sql})
    checks = scorer.score(question, outcome)
    last = checks[-1]
    result = _result(
        question,
        "answer",
        passed=last.matched,
        reason=None if last.matched else f"{last.schema_name}: {last.reason}",
        usage=usage,
    )
    return result.model_copy(update={"predicted_sql": outcome.sql, "checks": checks})


def _result(
    question: Question,
    outcome: Literal["answer", "clarification", "error", "crash"],
    *,
    passed: bool,
    reason: str | None,
    usage: Usage,
) -> QuestionResult:
    return QuestionResult(
        id=question.id,
        question=question.question,
        tags=question.tags,
        expect=question.expect,
        outcome=outcome,
        passed=passed,
        reason=reason,
        usage=usage,
    )


def _describe_crash(error: Exception) -> str:
    """Say what was raised and where. The message is left out: it can hold rows or a key."""
    frames = traceback.extract_tb(error.__traceback__)
    where = f" at {Path(frames[-1].filename).name}:{frames[-1].lineno}" if frames else ""
    return f"{type(error).__name__}{where}"


@dataclass(frozen=True)
class _Target:
    """A schema to score on, and the guard's view of it."""

    name: str
    context: GuardContext


class Scorer:
    """Compares predicted with gold SQL on each schema. Both go through the guard and executor."""

    def __init__(
        self,
        settings: Settings,
        database: Database,
        variants: Sequence[str],
    ) -> None:
        self._settings = settings
        self._database = database
        if database == "shop":
            self._shop = shop_adapter(settings)
            self._base = "shop"
            self._targets = [self._load_shop()]
            return
        self._base = "sakila" if database == "sakila" else BASE_SCHEMA
        self._connection = connect(settings, database)
        try:
            self._targets = [self._load_target(name) for name in (self._base, *variants)]
        except BaseException:
            self._connection.close()
            raise

    def __enter__(self) -> "Scorer":
        return self

    def __exit__(self, *_: object) -> None:
        if self._database != "shop":
            self._connection.close()

    def score(self, question: Question, answer: Answer) -> tuple[SchemaCheck, ...]:
        """Check the base schema first, then each variant, and stop at the first that differs."""
        checks: list[SchemaCheck] = []
        for target in self._targets:
            checks.append(self._check(target, question, answer.sql))
            if not checks[-1].matched:
                break
        return tuple(checks)

    def _check(self, target: _Target, question: Question, predicted_sql: str) -> SchemaCheck:
        if question.gold_sql is None:
            raise ValueError(f"{question.id} has no gold SQL to compare with")
        gold: ReadResult | None = None
        predicted: ReadResult | None = None
        try:
            gold = self._execute(question.gold_sql, target)
            predicted = self._execute(predicted_sql, target)
        except DbSayError as error:
            side = "gold SQL: " if gold is None else ""
            reason = f"{side}{error.code}: {error.message.splitlines()[0] if error.message else ''}"
            return SchemaCheck(
                schema_name=target.name,
                matched=False,
                reason=reason,
                gold_rows=len(gold.rows) if gold else None,
            )
        if gold.truncated or predicted.truncated:
            matched, why = False, f"more than {ROW_CAP} rows"
        else:
            comparison = compare(
                gold.rows,
                predicted.rows,
                gold_width=len(gold.columns),
                predicted_width=len(predicted.columns),
                order_matters=question.order_matters,
            )
            matched, why = comparison.matched, comparison.reason or ""
        return SchemaCheck(
            schema_name=target.name,
            matched=matched,
            reason=why or None,
            gold_rows=len(gold.rows),
            predicted_rows=len(predicted.rows),
        )

    def _execute(self, sql: str, target: _Target) -> ReadResult:
        if target.name != self._base:
            sql = move_to_schema(sql, target.name)
        decision = check(sql, target.context)
        if decision.guarded is None:
            raise GuardRejected("; ".join(decision.reasons))
        if self._database == "shop":
            return self._shop.run_read(decision.guarded, ReadLimits(row_cap=ROW_CAP))
        if isinstance(self._connection, psycopg.Connection) and self._connection.closed:
            self._connection = connect(self._settings, self._database)
        return run_read(self._connection, decision.guarded, ReadLimits(row_cap=ROW_CAP))

    def _load_shop(self) -> _Target:
        with self._shop.source() as source:
            found = list(source.tables())
        columns = {t.ref: {c.name: c.data_type for c in t.columns} for t in found}
        context = GuardContext(columns, default_schema="shop", row_cap=ROW_CAP, dialect="mongodb")
        return _Target("shop", context)

    def _load_target(self, schema: str) -> _Target:
        """Leave out partitions, as ingestion does. The variants have none."""
        if isinstance(self._connection, pymysql.Connection):
            found = list(introspect_mysql(self._connection, [schema]))
            self._connection.rollback()
            columns = {t.ref: {c.name: c.data_type for c in t.columns} for t in found}
            return _Target(
                schema,
                GuardContext(columns, default_schema=schema, row_cap=ROW_CAP, dialect="mysql"),
            )
        partitions = {
            name
            for (name,) in self._connection.execute(
                "select relname from pg_class"
                " where relnamespace = %s::regnamespace and relispartition",
                [schema],
            )
        }
        tables: dict[TableRef, dict[str, str]] = {}
        for _, table, column, data_type in load_columns(self._connection, [schema]):
            if table not in partitions:
                tables.setdefault(TableRef(schema=schema, name=table), {})[column] = data_type
        self._connection.rollback()
        return _Target(schema, GuardContext(tables, default_schema=schema, row_cap=ROW_CAP))


def move_to_schema(sql: str, schema: str) -> str:
    """Replace the schema name in `public.customer` or `public.mpaa_rating` with a variant's.

    Otherwise a correct query that spells out the schema would fail on every variant, because the
    guard only lets it see the variant. Names without a schema are left to search_path. SQL that
    doesn't parse comes back unchanged, for the guard to reject.
    """
    try:
        statement = sqlglot.parse_one(sql, read="postgres")
    except sqlglot.errors.SqlglotError:
        return sql
    for node in statement.find_all(exp.Table, exp.Column):
        if _is_base_schema(node.args.get("db")):
            node.set("db", exp.to_identifier(schema))
    for node in statement.find_all(exp.DataType):
        kind = node.args.get("kind")
        if isinstance(kind, exp.Dot) and _is_base_schema(kind.this):
            kind.set("this", exp.to_identifier(schema))
    return statement.sql(dialect="postgres")


def _is_base_schema(qualifier: object) -> bool:
    """Postgres lowercases names unless they are quoted."""
    if not isinstance(qualifier, exp.Identifier):
        return False
    name = qualifier.name if qualifier.args.get("quoted") else qualifier.name.lower()
    return name == BASE_SCHEMA
