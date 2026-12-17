"""Rules for INSERT, UPDATE and DELETE (LLD section 10, step 10) and their previews (LLD 10.2).

A write is allowed only if its preview can be trusted: a SELECT with the same WHERE clause has to
find the same rows, now and when the write runs.

A WHERE clause that is always true (`where true`) is allowed. There is no general way to spot one,
and the preview shows the count, which is what the approver decides on.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, NoReturn

from sqlglot import exp

from dbsay.guard import rules
from dbsay.guard.models import GuardContext, GuardedQuery, Rejected
from dbsay.models import Dialect, TableRef

SAMPLE_COLUMNS = 8
DIALECT: Dialect = "postgres"  # the only one with writes so far

# Anything sqlglot finds in a write that isn't listed here is rejected, so syntax nobody thought of
# is rejected too.
ALLOWED_PARTS: Mapping[type[exp.Expr], frozenset[str]] = {
    exp.Insert: frozenset({"this", "expression"}),
    exp.Update: frozenset({"this", "expressions", "where"}),
    exp.Delete: frozenset({"this", "where"}),
}
PART_MESSAGES = {
    "from_": "UPDATE ... FROM is not allowed; use a subquery in the WHERE clause",
    "using": "DELETE ... USING is not allowed; use a subquery in the WHERE clause",
    "tables": "a write can change only one table",
    "returning": "RETURNING is not allowed in a write",
    # With DO NOTHING the number of rows isn't known before it runs.
    "conflict": "ON CONFLICT is not allowed",
    "default": "INSERT ... DEFAULT VALUES is not allowed; name the columns and their values",
}
TARGET_PARTS = frozenset({"this", "db", "alias", "only"})


@dataclass(frozen=True)
class Assignment:
    """One `column = value`. `value` is None for DEFAULT, which only the database can work out."""

    column: str
    value: exp.Expr | None


@dataclass(frozen=True)
class ParsedWrite:
    kind: Literal["insert", "update", "delete"]
    target: TableRef
    table: exp.Table  # the target as written, with its alias
    primary_key: tuple[str, ...]
    where: exp.Expr | None  # None for an insert
    assignments: tuple[Assignment, ...] = ()  # update only
    rows: tuple[tuple[Assignment, ...], ...] = ()  # insert only


@dataclass(frozen=True)
class SampleColumn:
    """What one column of the preview select holds.

    `sources` are the columns whose values can show up in it, for deciding what to mask.
    """

    name: str
    role: Literal["key", "value", "before", "after"]
    sources: frozenset[str]


def check_write(statement: exp.Expression, context: GuardContext) -> ParsedWrite:
    """Check a write that passed the earlier steps. Raises Rejected."""
    if context.dialect != DIALECT:
        _reject("writes are not supported on MySQL yet")
    writes = [node for node in statement.walk() if isinstance(node, rules.WRITES)]
    if writes != [statement] or type(statement) not in ALLOWED_PARTS:
        _reject("a write has to be a single INSERT, UPDATE or DELETE")
    if statement.find(exp.With):
        _reject("WITH is not allowed in a write; use a subquery in the WHERE clause")
    if statement.find(exp.Parameter, exp.Placeholder):
        _reject("placeholders are not allowed in a write; put the values in the statement")
    for part, value in statement.args.items():
        if value and part not in ALLOWED_PARTS[type(statement)]:
            _reject(PART_MESSAGES.get(part) or f"{part.strip('_').upper()} is not allowed here")
    if isinstance(statement, exp.Insert):
        return _check_insert(statement, context)
    return _check_change(statement, context)


def _reject(reason: str) -> NoReturn:
    raise Rejected("write", reason)


def _check_target(table: object, context: GuardContext) -> tuple[exp.Table, TableRef]:
    if not isinstance(table, exp.Table) or not isinstance(table.this, exp.Identifier):
        _reject("the target has to be a plain table name")
    alias = table.args.get("alias")
    extra = any(value and part not in TARGET_PARTS for part, value in table.args.items())
    if extra or (alias is not None and alias.args.get("columns")):
        _reject("a write can change only one table, with nothing but an alias after its name")
    schema = table.args.get("db")
    target = TableRef(
        schema=rules._folded(schema, DIALECT) if schema is not None else context.default_schema,
        name=rules._folded(table.this, DIALECT),
    )
    if not context.primary_keys.get(target):
        _reject(f"{target} has no primary key, so the affected rows can't be checked")
    return table, target


def _check_insert(statement: exp.Insert, context: GuardContext) -> ParsedWrite:
    schema, values = statement.this, statement.expression
    if not isinstance(values, exp.Values) or values.args.get("alias"):
        _reject("INSERT ... SELECT is not allowed; write the rows out with VALUES")
    if not isinstance(schema, exp.Schema):
        _check_target(schema, context)
        _reject("name the columns in the INSERT")
    table, target = _check_target(schema.this, context)
    columns = _target_columns(schema.expressions, target, context)
    rows = []
    for row in values.expressions:
        if not isinstance(row, exp.Tuple) or len(row.expressions) != len(columns):
            _reject("every row needs one value for each named column")
        for value in row.expressions:
            if value.find(exp.Column, exp.Query):
                _reject("the values of an INSERT can't come from columns or subqueries")
        rows.append(
            tuple(
                Assignment(column, None if _is_default(value) else value)
                for column, value in zip(columns, row.expressions, strict=True)
            )
        )
    return ParsedWrite(
        kind="insert",
        target=target,
        table=table,
        primary_key=context.primary_keys[target],
        where=None,
        rows=tuple(rows),
    )


def _check_change(statement: exp.Expression, context: GuardContext) -> ParsedWrite:
    table, target = _check_target(statement.this, context)
    where = statement.args.get("where")
    if where is None:
        _reject("the statement has no WHERE clause, so it would change every row")
    _check_repeatable(where)
    is_update = isinstance(statement, exp.Update)
    assignments = _assignments(statement.expressions, target, context) if is_update else ()
    write = ParsedWrite(
        kind="update" if is_update else "delete",
        target=target,
        table=table,
        primary_key=context.primary_keys[target],
        where=where.this,
        assignments=assignments,
    )
    # The preview select sees the same names as the write, so the read rule covers both.
    rules.check_columns(preview_select(write, context)[0], context)
    return write


def _check_repeatable(where: exp.Expr) -> None:
    """Reject subqueries that may pick different rows each time they run on the same data.

    Volatile functions such as random() are not on the function allowlist. now() is, and stays
    the same within a transaction. If it moves a row in or out between the preview and the write,
    the comparison of primary keys finds that.
    """
    for node in where.walk():
        if isinstance(node, exp.TableSample):
            _reject("TABLESAMPLE picks random rows and is not allowed in a write")
        if isinstance(node, exp.Limit | exp.Fetch | exp.Offset):
            _reject("LIMIT and OFFSET are not allowed in a write: ties can pick different rows")
        if isinstance(node, exp.Window) or (isinstance(node, exp.Distinct) and node.args.get("on")):
            _reject("window functions and DISTINCT ON are not allowed in a write: ties can differ")


def _assignments(
    items: list[exp.Expr], target: TableRef, context: GuardContext
) -> tuple[Assignment, ...]:
    names: list[exp.Expression] = []
    values: list[exp.Expr] = []
    for item in items:
        column = item.this if isinstance(item, exp.EQ) else None
        if not isinstance(column, exp.Column) or column.args.get("table"):
            _reject("write each change in SET as column = value, without a table name")
        if item.expression.find(exp.Query):
            # The approver would see a value that can change before the write runs, and only the
            # affected rows are compared, not the values.
            _reject("subqueries in SET are not allowed; put the value in the statement")
        names.append(column.this)
        values.append(item.expression)
    if not names:
        _reject("the UPDATE changes nothing")
    columns = _target_columns(names, target, context)
    key = set(columns).intersection(context.primary_keys[target])
    if key:
        _reject(f"changing the primary key is not allowed: {', '.join(sorted(key))}")
    return tuple(
        Assignment(column, None if _is_default(value) else value)
        for column, value in zip(columns, values, strict=True)
    )


def _target_columns(
    names: list[exp.Expression], target: TableRef, context: GuardContext
) -> tuple[str, ...]:
    columns = tuple(rules._folded(name, DIALECT) for name in names)
    for position, column in enumerate(columns):
        if column not in context.tables[target]:
            raise Rejected("column", f"column {column} does not exist in {target}")
        if column in columns[:position]:
            _reject(f"column {column} is set twice")
    return columns


def _is_default(value: exp.Expr) -> bool:
    """DEFAULT is reserved, so without quotes it can't be a column. sqlglot has no node for it."""
    if isinstance(value, exp.Var):
        return value.name.upper() == "DEFAULT"
    return (
        isinstance(value, exp.Column)
        and not value.args.get("table")
        and not value.this.args.get("quoted")
        and value.name.lower() == "default"
    )


def parse_write(guarded: GuardedQuery, context: GuardContext) -> ParsedWrite:
    """Take apart a write that the guard has allowed. Raises Rejected if `context` forbids it."""
    if not isinstance(guarded, GuardedQuery) or guarded.kind != "write":
        raise TypeError("parse_write only accepts a GuardedQuery write")
    return check_write(rules.parse_single_statement(guarded.sql, DIALECT), context)


def key_select(write: ParsedWrite) -> exp.Select:
    """Return the select for the primary keys of the rows an update or delete changes.

    Like every select here it still has to go through the guard before it can run.
    """
    return _select(write, [_column(write, name) for name in write.primary_key])


def preview_select(
    write: ParsedWrite, context: GuardContext
) -> tuple[exp.Select, tuple[SampleColumn, ...]]:
    """Return the select behind a preview, and what its columns are, in order.

    The primary key comes first. A delete adds up to eight other columns. An update adds the
    current and the new value of each changed column, or only the current one for DEFAULT.
    """
    expressions: list[exp.Expr] = [_column(write, name) for name in write.primary_key]
    columns = [SampleColumn(name, "key", frozenset({name})) for name in write.primary_key]
    if write.kind == "delete":
        others = [name for name in context.tables[write.target] if name not in write.primary_key]
        for name in others[:SAMPLE_COLUMNS]:
            expressions.append(_column(write, name))
            columns.append(SampleColumn(name, "value", frozenset({name})))
    for assignment in write.assignments:
        name = assignment.column
        expressions.append(_column(write, name))
        columns.append(SampleColumn(name, "before", frozenset({name})))
        if assignment.value is not None:
            read = {
                rules._folded(node.this, DIALECT) for node in assignment.value.find_all(exp.Column)
            }
            expressions.append(assignment.value.copy())
            columns.append(SampleColumn(name, "after", frozenset({name, *read})))
    return _select(write, expressions), tuple(columns)


def _select(write: ParsedWrite, expressions: list[exp.Expr]) -> exp.Select:
    if write.where is None:
        raise ValueError("an insert has no rows to select")
    # Ordered, so that the sample is the same each time.
    return (
        exp.select(*expressions)
        .from_(write.table.copy())
        .where(write.where.copy())
        .order_by(*(_column(write, name) for name in write.primary_key))
    )


def _column(write: ParsedWrite, name: str) -> exp.Column:
    alias = write.table.args.get("alias")
    table = alias.this if alias is not None else write.table.this
    return exp.column(exp.to_identifier(name, quoted=True), table=table.copy())
