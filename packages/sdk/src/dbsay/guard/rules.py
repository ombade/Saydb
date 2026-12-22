"""The individual guard rules. Each raises Rejected or returns what the next one needs."""

import logging
import re
from collections.abc import Iterator, Mapping
from typing import NamedTuple

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError, SchemaError, SqlglotError
from sqlglot.optimizer.qualify import qualify

from dbsay.guard import functions_mysql, functions_pg, mysql
from dbsay.guard.models import GuardContext, Rejected
from dbsay.models import Dialect, TableRef

# sqlglot warns with the full statement text when it meets one it doesn't know. Statements can hold
# personal data, so they must not reach the logs.
logging.getLogger("sqlglot").setLevel(logging.ERROR)

MAX_BYTES = 20 * 1024
WRITES = (exp.Insert, exp.Update, exp.Delete, exp.Merge)
ANSI_CODES = re.compile(r"\x1b\[[0-9;]*m")
# Casting to these looks a name up in the catalog, which tells the caller whether it exists.
CATALOG_TYPE = re.compile(r"^reg[a-z]+\b", re.IGNORECASE)


class FunctionList(NamedTuple):
    classes: frozenset[type[exp.Expr]]
    names: frozenset[str]
    denied: Mapping[str, str]


FUNCTIONS: dict[Dialect, FunctionList] = {
    "postgres": FunctionList(
        functions_pg.ALLOWED_CLASSES, functions_pg.ALLOWED_NAMES, functions_pg.DENIED_PREFIXES
    ),
    "mysql": FunctionList(
        functions_mysql.ALLOWED_CLASSES,
        functions_mysql.ALLOWED_NAMES,
        functions_mysql.DENIED_PREFIXES,
    ),
}


def parse_single_statement(sql: str, dialect: Dialect) -> exp.Expression:
    if len(sql.encode("utf-8", errors="surrogatepass")) > MAX_BYTES:
        raise Rejected("size", f"the statement is longer than {MAX_BYTES // 1024} KB")
    if any("\ud800" <= character <= "\udfff" for character in sql):
        raise Rejected("parse", "the statement is not valid Unicode text")
    if dialect == "mysql":
        mysql.check_text(sql)
    try:
        parsed = sqlglot.parse(sql, read=dialect)
    except ParseError as error:
        raise Rejected("parse", f"syntax error: {_describe(error)}") from error
    except SqlglotError as error:  # the tokenizer's message quotes the SQL, so leave it out
        raise Rejected("parse", "syntax error: unterminated string or invalid token") from error
    # A trailing `; -- comment` parses as a Semicolon node.
    statements = [node for node in parsed if node and not isinstance(node, exp.Semicolon)]
    if not statements:
        raise Rejected("parse", "there is no statement to run")
    if len(statements) > 1:
        raise Rejected("single_statement", "send exactly one statement")
    statement = statements[0]
    assert isinstance(statement, exp.Expression)  # noqa: S101 - narrows the type for mypy
    return statement


def _describe(error: ParseError) -> str:
    if not error.errors:
        return "the statement could not be parsed"
    first = error.errors[0]
    return f"{first['description']} (line {first['line']}, column {first['col']})"


def check_statement_type(statement: exp.Expression, context: GuardContext) -> None:
    allowed: tuple[type[exp.Expression], ...] = (exp.Select, exp.SetOperation)
    if context.mode == "read_write":
        allowed += (exp.Insert, exp.Update, exp.Delete)
    if not isinstance(statement, allowed):
        name = statement.name if isinstance(statement, exp.Command) else statement.key
        raise Rejected("statement_type", f"{name.upper()} statements are not allowed")


def check_hidden_writes(statement: exp.Expression, context: GuardContext) -> bool:
    """Return whether the statement writes, at any depth. Reject it in read_only mode."""
    writes = [node for node in statement.walk() if isinstance(node, WRITES)]
    if writes and context.mode == "read_only":
        raise Rejected("hidden_write", f"the query contains {writes[0].key.upper()}")
    return bool(writes)


def check_blocked_clauses(statement: exp.Expression) -> None:
    if any(not select.expressions for select in statement.find_all(exp.Select)):
        # Postgres allows it, but written out again it can read differently: SELECT LIMIT 10.
        raise Rejected("blocked_clause", "a SELECT must name at least one column or value")
    if statement.find(exp.Lock):
        raise Rejected("blocked_clause", "row locks such as FOR UPDATE are not allowed")
    if statement.find(exp.Into):
        raise Rejected("blocked_clause", "SELECT INTO creates a table and is not allowed")


def check_functions(statement: exp.Expression, dialect: Dialect) -> None:
    for node in statement.walk():
        if isinstance(node, exp.Func):
            _check_function(node, dialect)
        elif isinstance(node, exp.Operator):
            raise Rejected("function", "the OPERATOR() syntax is not allowed")


def _check_function(node: exp.Func, dialect: Dialect) -> None:
    functions = FUNCTIONS[dialect]
    name = node.name.lower() if isinstance(node, exp.Anonymous) else node.sql_name().lower()
    for prefix, why in functions.denied.items():
        if name.startswith(prefix):
            raise Rejected("function", f"function {name} is not allowed: {why}")
    if isinstance(node, exp.Anonymous):
        known = name in functions.names
    else:
        known = type(node) in functions.classes
    if not known:
        raise Rejected("function", f"function {name} is not on the list of allowed functions")
    # `shop.upper(x)` is somebody's own function, whatever its name says.
    parent = node.parent
    if isinstance(parent, exp.Dot) and parent.expression is node:
        qualifier = parent.this.name.lower() if isinstance(parent.this, exp.Identifier) else ""
        if dialect != "postgres" or qualifier != "pg_catalog":
            raise Rejected("function", f"function {name} is called with a schema name")
    # Quoting picks out a name that may differ only by case from the one on the list. Functions
    # with their own class don't need this: they are always written out as the built-in.
    if isinstance(node, exp.Anonymous) and isinstance(node.this, exp.Identifier):
        raise Rejected("function", f"write the function name {name} without quotes")
    if (
        dialect == "postgres"
        and isinstance(node, exp.Cast)
        and CATALOG_TYPE.match(node.to.sql(dialect))
    ):
        raise Rejected("function", "casts to catalog types such as regclass are not allowed")


def check_tables(statement: exp.Expression, context: GuardContext) -> frozenset[TableRef]:
    """Return the real tables the statement touches. CTE names and table functions don't count."""
    found = set()
    for node in statement.find_all(exp.Table):
        if isinstance(node.this, exp.Func):
            continue  # check_functions has seen it
        if isinstance(node.parent, exp.Delete) and node.arg_key == "tables":
            # MySQL: `delete r from rental r join ...`. The name here may be an alias.
            raise Rejected("write", "a delete may name only one table")
        if not isinstance(node.this, exp.Identifier):
            raise Rejected("table", "only plain table names are allowed in FROM")
        name = _folded(node.this, context.dialect)
        schema = node.args.get("db")
        if schema is None and name in _visible_ctes(node, context.dialect):
            continue
        table = TableRef(
            schema=context.default_schema if schema is None else _folded(schema, context.dialect),
            name=name,
        )
        # One message for both cases, so it can't be used to find out which tables exist.
        if node.args.get("catalog") is not None or not context.permits(table):
            raise Rejected("table", f"unknown table, or not permitted: {table}")
        found.add(table)
    return frozenset(found)


def _folded(identifier: exp.Expression, dialect: Dialect) -> str:
    """Return the table name as the server looks it up.

    Postgres lowercases names unless they are quoted. MySQL on Linux compares them as written. It
    can be set to ignore case; this guard then rejects a name that isn't in its stored form.
    """
    if dialect == "mysql":
        return identifier.name
    quoted = bool(identifier.args.get("quoted"))
    return identifier.name if quoted else identifier.name.lower()


def _visible_ctes(table: exp.Expression, dialect: Dialect) -> Iterator[str]:
    """Yield the CTE names in scope at this table reference.

    Scope matters: in `with staff as (select * from staff) ...` the inner staff is the real table.
    Skipping every name that is also a CTE would let that query past the permission check.
    """
    node: exp.Expr = table
    while node.parent is not None:
        parent = node.parent
        if isinstance(parent, exp.With):
            for cte in parent.expressions:
                if cte is node:
                    if parent.args.get("recursive"):
                        yield _folded(cte.args["alias"].this, dialect)
                    break
                yield _folded(cte.args["alias"].this, dialect)
        else:
            with_clause = parent.args.get("with_")
            if with_clause is not None and with_clause is not node:
                for cte in with_clause.expressions:
                    yield _folded(cte.args["alias"].this, dialect)
        node = parent


def check_columns(statement: exp.Expression, context: GuardContext) -> None:
    """Reject unknown and ambiguous columns, including whole-row references like `to_json(c)`."""
    statement = statement.copy()
    ignore_case = context.dialect == "mysql"
    if ignore_case:
        mysql.fold_column_names(statement)
    permitted: dict[str, dict[str, dict[str, str]]] = {}
    for table, columns in context.tables.items():
        if context.permits(table):
            permitted.setdefault(table.schema_, {})[table.name] = {
                name.lower() if ignore_case else name: kind for name, kind in columns.items()
            }
    schema: dict[str, object] = {**permitted}
    try:
        qualified = qualify(
            statement,
            schema=schema,
            dialect=context.dialect,
            db=context.default_schema,
            expand_stars=False,
            validate_qualify_columns=True,
            quote_identifiers=False,
        )
    except (OptimizeError, SchemaError) as error:
        message = ANSI_CODES.sub("", str(error)).splitlines()[0]
        raise Rejected("column", message) from error
    whole_row = qualified.find(exp.TableColumn)
    if whole_row is not None:
        raise Rejected("column", f"{whole_row.name} is a table here; name the columns instead")
