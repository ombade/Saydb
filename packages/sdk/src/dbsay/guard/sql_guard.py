"""Entry point of the guard: check(sql, context) -> GuardDecision."""

from sqlglot import ErrorLevel, exp
from sqlglot.errors import UnsupportedError

from dbsay.guard import mysql, rules
from dbsay.guard.fanout import find_fanout
from dbsay.guard.models import GUARD_TOKEN, GuardContext, GuardDecision, GuardedQuery, Rejected
from dbsay.guard.mongo_writes import check_query
from dbsay.guard.rewrite import cap_rows
from dbsay.guard.writes import check_write
from dbsay.models import Dialect

GUARD_VERSION = "0.4.0"


def check(sql: str, context: GuardContext) -> GuardDecision:
    """Check one statement. Never raises for bad SQL; the decision says what's wrong.

    On MongoDB `sql` is a pipeline or a change, written as JSON (mongo_writes.py).

    The SQL in the result is written out again from the checked syntax tree, without comments.
    The database therefore runs what was checked, even where it would read the original text
    differently from sqlglot.
    """
    try:
        if context.dialect == "mongodb":
            guarded = check_query(sql, context, GUARD_VERSION)
        else:
            guarded = _check(sql, context)
        return GuardDecision(ok=True, guarded=guarded)
    except Rejected as rejected:
        return GuardDecision(ok=False, rule=rejected.rule, reasons=(rejected.reason,))
    except RecursionError:
        return GuardDecision(ok=False, rule="parse", reasons=("the statement is nested too deep",))


def _check(sql: str, context: GuardContext) -> GuardedQuery:
    statement = rules.parse_single_statement(sql, context.dialect)
    rules.check_statement_type(statement, context)
    is_write = rules.check_hidden_writes(statement, context)
    rules.check_blocked_clauses(statement)
    if context.dialect == "mysql":
        mysql.check_variables(sql)
        mysql.check_syntax(statement)
        mysql.drop_dual(statement)
    rules.check_functions(statement, context.dialect)
    tables = rules.check_tables(statement, context)
    if is_write or not isinstance(statement, exp.Query):
        check_write(statement, context)
        final: exp.Expr = statement
    else:
        rules.check_columns(statement, context)
        _check_fanout(statement, context)
        final = cap_rows(statement, context.row_cap + 1)
    return GuardedQuery(
        sql=_written_out(final, context.dialect),
        kind="write" if is_write else "read",
        tables=tables,
        default_schema=context.default_schema,
        guard_version=GUARD_VERSION,
        token=GUARD_TOKEN,
        dialect=context.dialect,
    )


def _check_fanout(statement: exp.Expression, context: GuardContext) -> None:
    if context.key_facts is None:
        return
    found = find_fanout(
        statement, context.key_facts, default_schema=context.default_schema, dialect=context.dialect
    )
    if found:
        raise Rejected("fan_out", " ".join(found))


def _written_out(statement: exp.Expr, dialect: Dialect) -> str:
    if dialect == "postgres":
        return statement.sql(dialect=dialect, comments=False)
    mysql.add_brackets(statement)
    try:
        # Quoting every name means the server can't read one as a keyword or as more SQL.
        return statement.sql(
            dialect=dialect, comments=False, identify=True, unsupported_level=ErrorLevel.RAISE
        )
    except UnsupportedError as error:
        raise Rejected("parse", "the query uses syntax that MySQL doesn't have") from error
