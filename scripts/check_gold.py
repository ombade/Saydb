"""Check the reference SQL of the eval datasets against the sample databases.

Usage: python scripts/check_gold.py pagila [sakila scale shop writes] [--show 5]

Questions: every gold query goes through the guard and runs on the read credential. It fails if it
is rejected, raises an error, returns no rows without being tagged "empty", or uses other tables
than `expected_tables` lists. The same goes for verified_queries.jsonl, and every sql_hint in
glossary.yaml has to run inside its wrapper query.
Writes: the preview of every proposal has to show the expected number of rows, and the guard has to
refuse the rest for the expected reason. Nothing is written.
Exits 1 if anything fails.
"""

import argparse
import sys
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

import psycopg
import pymysql
from dbsay.adapters.base import ReadLimits
from dbsay.adapters.mongodb.adapter import MongoDBAdapter
from dbsay.adapters.sql.common import run_read
from dbsay.adapters.sql.introspect_mysql import introspect_mysql
from dbsay.adapters.sql.introspect_pg import introspect_postgres
from dbsay.errors import DbSayError
from dbsay.evals.dataset import (
    DATASETS,
    load_dataset,
    load_glossary,
    load_verified_queries,
    load_write_cases,
)
from dbsay.evals.local import Database, connect_mysql, connect_postgres, load_settings, shop_adapter
from dbsay.evals.models import Question, WriteCase
from dbsay.guard import GuardContext, check
from dbsay.guard.fanout import KeyFacts
from dbsay.guard.writes import parse_write
from dbsay.models import Dialect, RawTable
from dbsay.writes.models import WriteLimits
from dbsay.writes.preview import build_preview

Connection = psycopg.Connection | pymysql.Connection | MongoDBAdapter

ROW_CAP = 10_000
DEFAULT_SCHEMAS: dict[Database, str] = {
    "pagila": "public",
    "scale": "public",
    "sakila": "sakila",
    "shop": "shop",
}

DIALECTS: dict[Database, Dialect] = {"sakila": "mysql", "shop": "mongodb"}


def connect(database: Database) -> Connection:
    """Connect with the read credential."""
    settings = load_settings()
    if database == "sakila":
        return connect_mysql(settings)
    if database == "shop":
        return shop_adapter(settings)
    return connect_postgres(settings, database)


def read_context(connection: Connection, database: Database) -> GuardContext:
    """Return what the guard needs to check a question. For scale that is every schema."""
    default_schema = DEFAULT_SCHEMAS[database]
    if isinstance(connection, MongoDBAdapter):
        with connection.source() as source:
            tables = list(source.tables())
    elif isinstance(connection, pymysql.Connection):
        tables = list(introspect_mysql(connection, [default_schema]))
    else:
        schemas = None if database == "scale" else [default_schema]
        tables = list(introspect_postgres(connection, schemas))
    if not isinstance(connection, MongoDBAdapter):
        connection.rollback()
    return GuardContext(
        tables=_columns(tables),
        default_schema=default_schema,
        row_cap=ROW_CAP,
        key_facts=KeyFacts.from_tables(tables),
        dialect=DIALECTS.get(database, "postgres"),
    )


def write_context(connection: psycopg.Connection) -> GuardContext:
    """Only the sandbox tables are known, because the write role can't see anything else."""
    tables = list(introspect_postgres(connection, ["sandbox"]))
    connection.rollback()
    return GuardContext(
        tables=_columns(tables),
        mode="read_write",
        default_schema="sandbox",
        primary_keys={table.ref: table.primary_key for table in tables},
    )


def _columns(tables: Iterable[RawTable]):
    return {
        table.ref: {column.name: column.data_type for column in table.columns} for table in tables
    }


def check_question(
    connection: Connection, context: GuardContext, question: Question, show: int = 0
) -> str | None:
    """Run one gold query and print its row count. Return what's wrong with it, or None."""
    if question.gold_sql is None:
        print(f"{question.id}  no SQL, expects {question.expect}")
        return None
    return check_read(
        connection,
        context,
        question.id,
        question.gold_sql,
        text=question.question,
        expected_tables=question.expected_tables,
        may_be_empty="empty" in question.tags,
        show=show,
    )


def check_read(
    connection: Connection,
    context: GuardContext,
    item_id: str,
    sql: str,
    *,
    text: str,
    expected_tables: Iterable[str] | None = None,
    may_be_empty: bool = False,
    show: int = 0,
) -> str | None:
    """Run one query and print its row count. Return what's wrong with it, or None."""
    decision = check(sql, context)
    if decision.guarded is None:
        return f"rejected by the guard: {'; '.join(decision.reasons)}"
    try:
        limits = ReadLimits(row_cap=ROW_CAP)
        if isinstance(connection, MongoDBAdapter):
            result = connection.run_read(decision.guarded, limits)
        else:
            result = run_read(connection, decision.guarded, limits)
    except DbSayError as error:
        return error.message
    print(f"{item_id}  {len(result.rows)} rows  {text}")
    for row in result.rows[:show]:
        print("       ", *row, sep=" | ")
    if result.truncated:
        return f"more than {ROW_CAP} rows"
    if not result.rows and not may_be_empty:
        return "EMPTY, not expected"
    used = {str(table) for table in decision.guarded.tables}
    if expected_tables is not None and used != set(expected_tables):
        return f"the query uses {sorted(used)}, the dataset says {sorted(expected_tables)}"
    return None


def check_write_case(
    connection: psycopg.Connection, context: GuardContext, case: WriteCase
) -> str | None:
    """Preview one write and print its row count. Return what's wrong with it, or None."""
    decision = check(case.reference_sql, context)
    reasons = "; ".join(decision.reasons)
    if case.refused_because is not None:
        print(f"{case.id}  refused: {reasons or 'no'}  {case.request}")
        if case.refused_because not in reasons:
            return f"should be refused because: {case.refused_because}"
        return None
    if decision.guarded is None:
        return f"rejected by the guard: {reasons}"
    write = parse_write(decision.guarded, context)
    try:
        preview, _ = build_preview(connection, write, context, WriteLimits())
    except DbSayError as error:
        return error.message
    print(f"{case.id}  {write.kind} {preview.affected_rows} rows  {case.request}")
    if (write.kind, preview.affected_rows) != (case.kind, case.affected_rows):
        return f"expected {case.kind} of {case.affected_rows} rows"
    return None


def check_questions(name: str, show: int = 0) -> int:
    """Check a dataset, print the result and return the number of failures."""
    dataset = load_dataset(name)
    terms, verified = load_glossary(name), load_verified_queries(name)
    failures = 0
    with closing(connect(dataset.header.db)) as connection:
        context = read_context(connection, dataset.header.db)
        for question in dataset.questions:
            failures += _report(question.id, check_question(connection, context, question, show))
        for term in terms:
            problem = check_read(
                connection, context, term.id, term.example_sql(), text="(sql_hint)", show=show
            )
            failures += _report(term.id, problem)
        for query in verified:
            problem = check_read(
                connection,
                context,
                query.id,
                query.sql,
                text=query.question,
                expected_tables=[str(table) for table in query.tables],
                show=show,
            )
            failures += _report(query.id, problem)
    without_sql = sum(question.gold_sql is None for question in dataset.questions)
    print(
        f"{name}: {len(dataset.questions)} questions, {without_sql} without SQL, "
        f"{len(terms)} glossary terms, {len(verified)} verified queries, {failures} failures"
    )
    return failures


def check_writes(name: str = "writes") -> int:
    """Check a cases.jsonl, print the result and return the number of failures."""
    dataset = load_write_cases(name)
    failures = 0
    with closing(connect_postgres(load_settings(), "pagila")) as connection:
        context = write_context(connection)
        for case in dataset.cases:
            failures += _report(case.id, check_write_case(connection, context, case))
    print(f"{name}: {len(dataset.cases)} write requests, {failures} failures")
    return failures


def _report(item_id: str, problem: str | None) -> bool:
    if problem:
        print(f"{item_id}  FAILED {problem}")
    return problem is not None


def is_write_dataset(name: str, root: Path = DATASETS) -> bool:
    return (root / name / "cases.jsonl").is_file()


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("datasets", nargs="+", metavar="dataset")
    parser.add_argument("--show", type=int, default=0, metavar="N", help="print the first N rows")
    arguments = parser.parse_args()
    failures = 0
    for name in arguments.datasets:
        if is_write_dataset(name):
            failures += check_writes(name)
        else:
            failures += check_questions(name, arguments.show)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
