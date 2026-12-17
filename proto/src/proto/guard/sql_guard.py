"""Entry point of the guard: check(sql, context) -> GuardDecision."""

from sqlglot import exp

from proto.guard import rules
from proto.guard.fanout import find_fanout
from proto.guard.models import GUARD_TOKEN, GuardContext, GuardDecision, GuardedSQL, Rejected
from proto.guard.rewrite import cap_rows
from proto.guard.writes import check_write

GUARD_VERSION = "0.2.0"


def check(sql: str, context: GuardContext) -> GuardDecision:
    """Check one Postgres statement. Never raises for bad SQL; the decision says what's wrong.

    The SQL in the result is written out again from the checked syntax tree, without comments.
    The database therefore runs what was checked, even where it would read the original text
    differently from sqlglot.
    """
    try:
        return GuardDecision(ok=True, guarded=_check(sql, context))
    except Rejected as rejected:
        return GuardDecision(ok=False, rule=rejected.rule, reasons=(rejected.reason,))
    except RecursionError:
        return GuardDecision(ok=False, rule="parse", reasons=("the statement is nested too deep",))


def _check(sql: str, context: GuardContext) -> GuardedSQL:
    statement = rules.parse_single_statement(sql)
    rules.check_statement_type(statement, context)
    is_write = rules.check_hidden_writes(statement, context)
    rules.check_blocked_clauses(statement)
    rules.check_functions(statement)
    tables = rules.check_tables(statement, context)
    if is_write or not isinstance(statement, exp.Query):
        check_write(statement, context)
        final: exp.Expr = statement
    else:
        rules.check_columns(statement, context)
        _check_fanout(statement, context)
        final = cap_rows(statement, context.row_cap + 1)
    return GuardedSQL(
        sql=final.sql(dialect=rules.DIALECT, comments=False),
        kind="write" if is_write else "read",
        tables=tables,
        default_schema=context.default_schema,
        guard_version=GUARD_VERSION,
        token=GUARD_TOKEN,
    )


def _check_fanout(statement: exp.Expression, context: GuardContext) -> None:
    if context.key_facts is None:
        return
    found = find_fanout(
        statement, context.key_facts, default_schema=context.default_schema, dialect=rules.DIALECT
    )
    if found:
        raise Rejected("fan_out", " ".join(found))
