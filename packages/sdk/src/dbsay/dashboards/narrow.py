"""Add filters to a chart's query, and work out what a click on it means (ADR 0010).

A chart's SQL is an aggregate, so a filter has to go inside it, next to the table that has the
column. Everything here works on the parsed statement. A filter value becomes a literal node and
is never joined into text. What comes out is still only text to the rest of the program: it has
to pass the guard before it runs.

The statement given in has already passed the guard, so its names are known to resolve.
"""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal

from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import Scope, traverse_scope

from dbsay.dashboards.routes import Route, only_route
from dbsay.guard import GuardContext
from dbsay.guard.models import Rejected
from dbsay.guard.rules import parse_single_statement
from dbsay.models import TableRef

MAX_VALUES = 50
MAX_ROW_COLUMNS = 12
MIN_PER_TABLE = 3

Unit = Literal["day", "week", "month", "quarter", "year"]
UNITS: Mapping[str, Unit] = {
    "DAY": "day", "WEEK": "week", "MONTH": "month", "QUARTER": "quarter", "YEAR": "year"
}  # fmt: skip
NUMERIC = ("int", "numeric", "decimal", "real", "double", "float", "serial", "year", "bit")
DATES = ("date", "timestamp", "datetime")
Value = str | int | float | bool | None


class BadFilter(ValueError):
    """A filter that can't be used, such as text for a number column."""


@dataclass(frozen=True)
class ColumnValues:
    """Keep the rows where `column` (`schema.table.column`) has one of the values."""

    column: str
    values: tuple[Value, ...]


@dataclass(frozen=True)
class ColumnRange:
    """Keep the rows from `start` up to, not including, `end`."""

    column: str
    start: date | None = None
    end: date | None = None


Filter = ColumnValues | ColumnRange


@dataclass(frozen=True)
class Narrowed:
    """`applied` holds the columns of the filters that were added to `sql`."""

    sql: str
    applied: frozenset[str]


@dataclass(frozen=True)
class Output:
    """A column of the result. With `column`, a click on its value can filter by that column;
    with `unit` as well, by the span of time the value starts."""

    name: str
    column: str | None = None
    unit: Unit | None = None


def narrow(sql: str, filters: Sequence[Filter], context: GuardContext) -> Narrowed:
    """Add each filter wherever the statement reads its table. Raises BadFilter.

    Values of a table the statement doesn't read are followed along foreign keys if there is one
    way to do it (ADR 0011). Any other filter that can't be added is left out of `applied`, and
    so is every filter on a statement this module can't follow.
    """
    statement = _parse(sql, context)
    if statement is None or not filters:
        return Narrowed(sql, frozenset())
    applied = set()
    for item in filters:
        table, column, data_type = _column(item.column, context)
        # Built for every filter, so a bad value is reported even where nothing is narrowed.
        condition = _condition(item, column, data_type)
        optional = isinstance(item, ColumnRange)
        places = [(*place, condition) for place in _places(statement, table, context)]
        if not places and not optional:
            places = _linked_places(statement, table, condition, context)
        if not places or not _in_every_branch(statement, places):
            continue
        for select, source, added in places:
            _add(select, source, added, optional=optional)
        applied.add(item.column)
    if not applied:
        return Narrowed(sql, frozenset())
    return Narrowed(statement.sql(dialect=context.dialect, comments=False), frozenset(applied))


def outputs(sql: str, context: GuardContext) -> tuple[Output, ...]:
    """The result's columns in order, or nothing if the statement can't be followed."""
    statement = _parse(sql, context)
    if statement is None:
        return ()
    root = _scopes(statement)[-1]
    if not isinstance(root.expression, exp.Select):
        return tuple(Output(name) for name in statement.named_selects)
    return tuple(
        _output(selected.alias_or_name, selected.unalias(), root, context)
        for selected in root.expression.selects
    )


def rows_behind(sql: str, context: GuardContext, limit: int) -> str | None:
    """The rows the statement aggregates: the same tables, joins and conditions, not summed.

    None unless the statement is one SELECT that reads tables only. The columns come from the
    tables whose values the chart shows; tables that only link others are left out.
    """
    statement = _parse(sql, context)
    if not isinstance(statement, exp.Select):
        return None
    scopes = _scopes(statement)
    if len(scopes) != 1:
        return None
    tables = [
        (node, table)
        for node, source in scopes[0].selected_sources.values()
        if isinstance(source, exp.Table) and (table := _table(source, context)) is not None
    ]
    if not tables or len(tables) != len(scopes[0].selected_sources):
        return None
    shown = [pair for pair in tables if _is_shown(statement, pair[0], pair[1], context)]
    for part in ("distinct", "group", "having", "order", "limit", "offset", "windows", "qualify"):
        statement.set(part, None)
    statement.set("expressions", _row_columns(shown or tables, context))
    return statement.limit(limit, copy=False).sql(dialect=context.dialect, comments=False)


def _is_shown(
    statement: exp.Select, node: exp.Expr, table: TableRef, context: GuardContext
) -> bool:
    alias = _alias(node).name.lower()
    return any(
        column.table.lower() == alias
        if column.table
        else column.name.lower() in context.tables[table]
        for selected in statement.selects
        for column in selected.find_all(exp.Column)
    )


def _row_columns(
    tables: Sequence[tuple[exp.Expr, TableRef]], context: GuardContext
) -> list[exp.Expr]:
    share = max(MIN_PER_TABLE, MAX_ROW_COLUMNS // len(tables))
    chosen: list[exp.Expr] = []
    names: set[str] = set()
    for node, table in tables:
        for name in list(context.tables[table])[:share]:
            if len(chosen) == MAX_ROW_COLUMNS:
                return chosen
            label = name if name not in names else f"{table.name}_{name}"
            if label in names:
                continue  # the same table twice
            names.add(label)
            chosen.append(exp.alias_(_reference(node, name), label, quoted=True))
    return chosen


def _parse(sql: str, context: GuardContext) -> exp.Query | None:
    try:
        statement = parse_single_statement(sql, context.dialect)
        if not isinstance(statement, exp.Query) or not _scopes(statement):
            return None
    except (Rejected, SqlglotError, RecursionError):
        return None
    if any(clause.args.get("recursive") for clause in statement.find_all(exp.With)):
        return None
    return statement


def _scopes(statement: exp.Expr) -> list[Scope]:
    """Every SELECT in the statement, the outermost last."""
    assert isinstance(statement, exp.Expression)  # noqa: S101 - every query node is one
    return list(traverse_scope(statement))


def _places(
    statement: exp.Query, table: TableRef, context: GuardContext
) -> Iterator[tuple[exp.Select, exp.Expr]]:
    """Every SELECT that reads the table directly, with the node that names it there."""
    for scope in _scopes(statement):
        if not isinstance(scope.expression, exp.Select):
            continue
        for node, source in scope.selected_sources.values():
            if isinstance(source, exp.Table) and _table(source, context) == table:
                yield scope.expression, node


Place = tuple[exp.Select, exp.Expr, exp.Expr]  # the SELECT, its table, the condition to add


def _linked_places(
    statement: exp.Query, goal: TableRef, condition: exp.Expr, context: GuardContext
) -> list[Place]:
    """Every SELECT whose rows belong to rows of `goal`, with a condition that says so.

    Empty if one of them could be linked in several ways: narrowing only the others would mix
    two sets of rows.
    """
    places: list[Place] = []
    for scope in _scopes(statement):
        if not isinstance(scope.expression, exp.Select):
            continue
        tables = [
            (node, table)
            for node, source in scope.selected_sources.values()
            if isinstance(source, exp.Table) and (table := _table(source, context)) is not None
        ]
        if not tables:
            continue
        found = only_route([table for _, table in tables], goal, context)
        if found is None:
            return []
        start, route = found
        node = next(node for node, table in tables if table == start)
        places.append((scope.expression, node, _through(route, condition)))
    return places


def _through(route: Route, condition: exp.Expr) -> exp.Expr:
    """`column in (select key from table where ...)`, once for each step. Unlike a join it
    can't repeat a row, so sums stay right."""
    first, *rest = route
    below = _through(tuple(rest), condition) if rest else condition.copy()
    source = exp.alias_(
        exp.table_(
            exp.to_identifier(first.table.name, quoted=True),
            db=exp.to_identifier(first.table.schema_, quoted=True),
        ),
        "linked",
        table=True,
    )
    for column in _own_columns(below):
        column.set("table", exp.to_identifier("linked"))
    key = exp.column(exp.to_identifier(first.key, quoted=True), table=exp.to_identifier("linked"))
    inner = exp.select(key).from_(source).where(below)
    return exp.In(
        this=exp.column(exp.to_identifier(first.column, quoted=True)), query=inner.subquery()
    )


def _own_columns(condition: exp.Expr) -> list[exp.Column]:
    """The columns of a condition that aren't inside a subquery of it."""
    return [
        column
        for column in condition.find_all(exp.Column)
        if column.find_ancestor(exp.Select) is None
    ]


def _in_every_branch(statement: exp.Query, places: Sequence[Place]) -> bool:
    """Narrowing one side of a UNION only would mix two different sets of rows."""
    narrowed = {id(select) for select, _, _ in places}
    for union in statement.find_all(exp.SetOperation):
        sides = [
            any(id(select) in narrowed for select in side.find_all(exp.Select))
            for side in (union.this, union.expression)
        ]
        if any(sides) and not all(sides):
            return False
    return True


def _add(select: exp.Select, source: exp.Expr, condition: exp.Expr, *, optional: bool) -> None:
    """Put the condition in WHERE, or for a range in the ON of the source's own LEFT JOIN."""
    located = condition.copy()
    for column in _own_columns(located):
        column.set("table", _alias(source))
    join = source.parent
    if (
        optional
        and isinstance(join, exp.Join)
        and join.side.upper() == "LEFT"
        and join.args.get("on") is not None
    ):
        join.set("on", exp.and_(join.args["on"], located, copy=False))
        return
    select.where(located, copy=False)


def _condition(item: Filter, column: str, data_type: str) -> exp.Expr:
    """The filter as a condition on a column that has no table yet."""
    name = exp.column(exp.to_identifier(column, quoted=True))
    if isinstance(item, ColumnRange):
        if not _is(data_type, DATES):
            raise BadFilter(f"{item.column} is not a date")
        parts: list[exp.Expr] = []
        if item.start is not None:
            parts.append(exp.GTE(this=name.copy(), expression=_date(item.start)))
        if item.end is not None:
            parts.append(exp.LT(this=name.copy(), expression=_date(item.end)))
        if not parts:
            raise BadFilter("a date range needs a start or an end")
        return exp.and_(*parts)
    if not 1 <= len(item.values) <= MAX_VALUES:
        raise BadFilter(f"a filter takes 1 to {MAX_VALUES} values")
    literals = [_literal(value, data_type) for value in item.values if value is not None]
    parts = []
    if literals:
        parts.append(exp.In(this=name.copy(), expressions=literals))
    if None in item.values:
        parts.append(exp.Is(this=name.copy(), expression=exp.Null()))
    return exp.or_(*parts)


def _literal(value: str | int | float | bool, data_type: str) -> exp.Expr:
    if data_type.lower().startswith("bool"):
        if not isinstance(value, bool):
            raise BadFilter("this column takes true or false")
        return exp.Boolean(this=value)
    if _is(data_type, NUMERIC):
        try:
            number = Decimal(str(value))
        except InvalidOperation:
            number = Decimal("NaN")
        if isinstance(value, bool) or not number.is_finite():
            raise BadFilter("this column takes numbers")
        return exp.Literal.number(format(number, "f"))
    return exp.Literal.string(str(value))


def _date(value: date) -> exp.Expr:
    return exp.cast(exp.Literal.string(value.isoformat()), "date")


def _is(data_type: str, kinds: Sequence[str]) -> bool:
    name = data_type.lower().split("(")[0].strip()
    # bigint, smallint and tinyint end in "int"; point and interval must not count as numbers.
    if kinds is NUMERIC and name.endswith("int") and name != "point":
        return True
    return name != "interval" and any(name.startswith(kind) for kind in kinds)


def _column(name: str, context: GuardContext) -> tuple[TableRef, str, str]:
    """Look up `schema.table.column` among the tables the caller may read."""
    for table, columns in context.tables.items():
        prefix = f"{table}."
        if name.startswith(prefix) and context.permits(table):
            column = name.removeprefix(prefix)
            if column in columns:
                return table, column, columns[column]
    raise BadFilter("unknown column, or not permitted")


def _table(source: exp.Table, context: GuardContext) -> TableRef | None:
    """The real table a source reads, or None for a table function and the like."""
    if not isinstance(source.this, exp.Identifier):
        return None
    schema = source.args.get("db")
    table = TableRef(
        schema=context.default_schema if schema is None else _folded(schema, context),
        name=_folded(source.this, context),
    )
    return table if context.permits(table) else None


def _folded(identifier: exp.Expr, context: GuardContext) -> str:
    if context.dialect == "mysql" or identifier.args.get("quoted"):
        return identifier.name
    return identifier.name.lower()


def _alias(source: exp.Expr) -> exp.Expr:
    alias = source.args.get("alias")
    name: exp.Expr = alias.this if alias is not None and alias.this is not None else source.this
    return name.copy()


def _reference(source: exp.Expr, column: str) -> exp.Column:
    return exp.Column(this=exp.to_identifier(column, quoted=True), table=_alias(source))


def _output(name: str, expression: exp.Expr, scope: Scope, context: GuardContext) -> Output:
    """Follow a selected expression to the base column it shows, through subqueries and CTEs."""
    unit: Unit | None = None
    while isinstance(expression, exp.Paren | exp.Cast) or _truncated(expression):
        if _truncated(expression):
            found = UNITS.get(expression.text("unit").upper())
            if found is None or unit is not None:
                return Output(name)
            unit = found
        elif isinstance(expression, exp.Cast) and not _keeps_value(expression):
            return Output(name)
        expression = expression.this
    if not isinstance(expression, exp.Column):
        return Output(name)
    for node, source in _sources(expression, scope):
        if isinstance(source, Scope):
            inner = source.expression
            if not isinstance(inner, exp.Select):
                return Output(name)
            for selected in inner.selects:
                if selected.alias_or_name.lower() == expression.name.lower():
                    below = _output(name, selected.unalias(), source, context)
                    if unit is not None and below.unit is not None:
                        return Output(name)
                    return Output(name, below.column, unit or below.unit)
            continue
        table = _table(node, context) if isinstance(node, exp.Table) else None
        column = _folded(expression.this, context) if table else ""
        if table is None or column not in context.tables[table]:
            continue
        is_date = _is(context.tables[table][column], DATES)
        if (unit is not None) != is_date:
            return Output(name)  # a moment in time isn't a useful thing to filter by
        return Output(name, f"{table}.{column}", unit)
    return Output(name)


def _sources(column: exp.Column, scope: Scope) -> Iterator[tuple[exp.Expr, object]]:
    for alias, (node, source) in scope.selected_sources.items():
        if not column.table or column.table.lower() == alias.lower():
            yield node, source


def _truncated(expression: exp.Expr) -> bool:
    return isinstance(expression, exp.DateTrunc | exp.TimestampTrunc)


def _keeps_value(cast: exp.Cast) -> bool:
    """A cast to a date or to text shows the same value. A cast to a whole number may round."""
    return cast.to.is_type("date", "timestamp", "timestamptz", "text", "varchar")
