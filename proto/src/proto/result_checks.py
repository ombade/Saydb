"""Look at what a read returned and say what is suspicious about it (LLD 9.8).

Messages can hold values the question named and values sampled from columns that aren't personal
data, never values from the result rows.
"""

from collections.abc import Iterator, Mapping
from typing import Literal

import sqlglot
from pydantic import BaseModel, ConfigDict
from sqlglot import exp
from sqlglot.optimizer.scope import Scope, traverse_scope

from proto.execute import ReadResult
from proto.guard import GuardedSQL, TableRef
from proto.ingest.sampling import DistinctValues

Check = Literal[
    "row_explosion", "truncated_without_order", "unseen_filter_value", "empty", "null_aggregates"
]
EXPLOSION_FACTOR = 2
# sqlglot files these under aggregates, but they pick a value from another row.
ROW_PICKERS = (exp.Lag, exp.Lead, exp.FirstValue, exp.LastValue, exp.NthValue)


class ResultWarning(BaseModel):
    """`blocking` means ask the user before showing the result. `options` are answers to offer."""

    model_config = ConfigDict(frozen=True)

    check: Check
    message: str
    blocking: bool
    options: tuple[str, ...] = ()


def check_result(
    guarded: GuardedSQL,
    result: ReadResult,
    *,
    row_estimates: Mapping[TableRef, int | None],
    distinct: Mapping[TableRef, Mapping[str, DistinctValues]],
    dialect: str = "postgres",
) -> list[ResultWarning]:
    """Run the five checks, blocking warnings first. Missing estimates or values skip a check."""
    statement = sqlglot.parse_one(guarded.sql, read=dialect)
    if not isinstance(statement, exp.Query):
        raise TypeError("check_result only accepts a read")
    if result.rows:
        warnings = [
            *_row_explosion(statement, guarded, result, row_estimates),
            *_truncated_without_order(statement, result),
            *_null_aggregates(statement, result),
        ]
    else:
        warnings = list(_unseen_values(statement, guarded, distinct, dialect)) or [
            ResultWarning(check="empty", message="No rows match.", blocking=False)
        ]
    return sorted(warnings, key=lambda warning: not warning.blocking)


def _row_explosion(
    statement: exp.Query,
    guarded: GuardedSQL,
    result: ReadResult,
    row_estimates: Mapping[TableRef, int | None],
) -> Iterator[ResultWarning]:
    """Can't fire for a table larger than half the row cap, because the result is cut there."""
    estimates = [row_estimates.get(table) for table in guarded.tables]
    known = [estimate for estimate in estimates if estimate]
    if len(known) < len(estimates) or not known or not statement.find(exp.Join, exp.AggFunc):
        return
    if len(result.rows) > EXPLOSION_FACTOR * max(known):
        count = f"{'more than ' if result.truncated else ''}{len(result.rows)}"
        yield ResultWarning(
            check="row_explosion",
            message=f"The query returned {count} rows, but its largest table has about"
            f" {max(known)}. A join is probably missing a condition.",
            blocking=True,
        )


def _truncated_without_order(statement: exp.Query, result: ReadResult) -> Iterator[ResultWarning]:
    if result.truncated and _uncapped(statement).args.get("order") is None:
        yield ResultWarning(
            check="truncated_without_order",
            message=f"Only {len(result.rows)} rows are shown and the query has no ORDER BY, so"
            " which ones is arbitrary.",
            blocking=False,
        )


def _uncapped(statement: exp.Query) -> exp.Query:
    """Undo the guard's `select * from (...) as q limit n`, which it adds around some limits."""
    source = statement.args.get("from_")
    if (
        isinstance(statement, exp.Select)
        and statement.is_star
        and isinstance(source, exp.From)
        and isinstance(source.this, exp.Subquery)
        and isinstance(source.this.this, exp.Query)
        and not any(statement.args.get(part) for part in ("joins", "where", "order", "group"))
    ):
        return source.this.this
    return statement


def _unseen_values(
    statement: exp.Query,
    guarded: GuardedSQL,
    distinct: Mapping[TableRef, Mapping[str, DistinctValues]],
    dialect: str,
) -> Iterator[ResultWarning]:
    """Values are only compared with a complete list. A partial one may be missing this value."""
    seen = set()
    for scope in traverse_scope(statement):
        for column, literals in _filters(scope):
            found = _known_values(column, scope, guarded, distinct)
            if found is None or not found[1].complete:
                continue
            table, known = found
            # MySQL compares text without regard to case, and char columns are padded.
            fold = str.casefold if dialect == "mysql" else str
            values = {fold(value.rstrip()) for value in known.values}
            for literal in literals:
                key = (table, column.name, literal)
                if fold(literal.rstrip()) in values or key in seen:
                    continue
                seen.add(key)
                yield ResultWarning(
                    check="unseen_filter_value",
                    message=f"No rows match, and {table.name}.{column.name} is never"
                    f" '{literal}'. Which value did you mean?",
                    blocking=True,
                    options=known.values,
                )


def _filters(scope: Scope) -> Iterator[tuple[exp.Column, list[str]]]:
    """Yield each `column = 'text'` and `column in ('text', ...)` of the WHERE clause."""
    where = scope.expression.args.get("where")
    if where is None:
        return
    conditions = {id(node) for node in where.walk(prune=lambda node: isinstance(node, exp.Not))}
    for node in scope.find_all(exp.EQ, exp.In):
        if id(node) not in conditions:
            continue
        sides = [node.this, *node.expressions]
        if isinstance(node, exp.EQ):
            sides.append(node.expression)
        sides = [side.this if isinstance(side, exp.Cast) else side for side in sides]
        columns = [side for side in sides if isinstance(side, exp.Column)]
        literals = [side.name for side in sides if isinstance(side, exp.Literal) and side.is_string]
        if len(columns) == 1 and literals:
            yield columns[0], literals


def _known_values(
    column: exp.Column,
    scope: Scope,
    guarded: GuardedSQL,
    distinct: Mapping[TableRef, Mapping[str, DistinctValues]],
) -> tuple[TableRef, DistinctValues] | None:
    """Find the column's sampled values. The guard has rejected ambiguous names already."""
    for alias, source in scope.sources.items():
        if not isinstance(source, exp.Table) or column.table not in ("", alias):
            continue
        table = TableRef(schema=source.db or guarded.default_schema, name=source.name)
        known = distinct.get(table, {}).get(column.name)
        if known is not None:
            return table, known
    return None


def _null_aggregates(statement: exp.Query, result: ReadResult) -> Iterator[ResultWarning]:
    query = _uncapped(statement)
    scopes = {id(scope.expression): scope for scope in traverse_scope(statement)}
    scope = scopes.get(id(query))
    if not isinstance(query, exp.Select) or scope is None or query.is_star:
        return
    positions = [
        index for index, part in enumerate(query.selects) if _is_aggregate(part.unalias(), scope)
    ]
    if positions and all(row[index] is None for row in result.rows for index in positions):
        names = ", ".join(result.columns[index] for index in positions)
        yield ResultWarning(
            check="null_aggregates",
            message=f"Every calculated value is empty ({names}). The filters probably leave"
            " nothing to calculate from.",
            blocking=False,
        )


def _is_aggregate(expression: exp.Expr, scope: Scope) -> bool:
    """Whether the column holds an aggregate, here or in the subquery or CTE it comes from."""
    if any(not isinstance(node, ROW_PICKERS) for node in expression.find_all(exp.AggFunc)):
        return True
    if not isinstance(expression, exp.Column):
        return False
    names = [expression.table] if expression.table else list(scope.selected_sources)
    for name in names:
        source = scope.sources.get(name)
        if isinstance(source, Scope) and isinstance(source.expression, exp.Select):
            for part in source.expression.selects:
                if part.alias_or_name == expression.name:
                    return _is_aggregate(part.unalias(), source)
    return False
