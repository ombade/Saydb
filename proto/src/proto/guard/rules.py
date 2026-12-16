"""The individual guard rules. Each raises Rejected or returns what the next one needs."""

import logging
import re
from collections.abc import Iterator

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError, SchemaError, SqlglotError
from sqlglot.optimizer.qualify import qualify

from proto.guard.functions_pg import ALLOWED_CLASSES, ALLOWED_NAMES, DENIED_PREFIXES
from proto.guard.models import GuardContext, Rejected, TableRef

# sqlglot warns with the full statement text when it meets one it doesn't know. Statements can hold
# personal data, so they must not reach the logs.
logging.getLogger("sqlglot").setLevel(logging.ERROR)

DIALECT = "postgres"
MAX_BYTES = 20 * 1024
WRITES = (exp.Insert, exp.Update, exp.Delete, exp.Merge)
ANSI_CODES = re.compile(r"\x1b\[[0-9;]*m")
# Casting to these looks a name up in the catalog, which tells the caller whether it exists.
CATALOG_TYPE = re.compile(r"^reg[a-z]+\b", re.IGNORECASE)


def parse_single_statement(sql: str) -> exp.Expression:
    if len(sql.encode("utf-8", errors="surrogatepass")) > MAX_BYTES:
        raise Rejected("size", f"the statement is longer than {MAX_BYTES // 1024} KB")
    try:
        parsed = sqlglot.parse(sql, read=DIALECT)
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
    if statement.find(exp.Lock):
        raise Rejected("blocked_clause", "row locks such as FOR UPDATE are not allowed")
    if statement.find(exp.Into):
        raise Rejected("blocked_clause", "SELECT INTO creates a table and is not allowed")


def check_functions(statement: exp.Expression) -> None:
    for node in statement.walk():
        if isinstance(node, exp.Func):
            _check_function(node)
        elif isinstance(node, exp.Operator):
            raise Rejected("function", "the OPERATOR() syntax is not allowed")


def _check_function(node: exp.Func) -> None:
    name = node.name.lower() if isinstance(node, exp.Anonymous) else node.sql_name().lower()
    for prefix, why in DENIED_PREFIXES.items():
        if name.startswith(prefix):
            raise Rejected("function", f"function {name} is not allowed: {why}")
    known = name in ALLOWED_NAMES if isinstance(node, exp.Anonymous) else _has_allowed_class(node)
    if not known:
        raise Rejected("function", f"function {name} is not on the list of allowed functions")
    # `shop.upper(x)` is somebody's own function, whatever its name says.
    parent = node.parent
    if isinstance(parent, exp.Dot) and parent.expression is node:
        qualifier = parent.this.name.lower() if isinstance(parent.this, exp.Identifier) else ""
        if qualifier != "pg_catalog":
            raise Rejected("function", f"function {name} is called with a schema name")
    # Quoting picks out a name that may differ only by case from the one on the list. Functions
    # with their own class don't need this: they are always written out as the built-in.
    if isinstance(node, exp.Anonymous) and isinstance(node.this, exp.Identifier):
        raise Rejected("function", f"write the function name {name} without quotes")
    if isinstance(node, exp.Cast) and CATALOG_TYPE.match(node.to.sql(DIALECT)):
        raise Rejected("function", "casts to catalog types such as regclass are not allowed")


def _has_allowed_class(node: exp.Func) -> bool:
    return type(node) in ALLOWED_CLASSES


def check_tables(statement: exp.Expression, context: GuardContext) -> frozenset[TableRef]:
    """Return the real tables the statement touches. CTE names and table functions don't count."""
    found = set()
    for node in statement.find_all(exp.Table):
        if isinstance(node.this, exp.Func):
            continue  # check_functions has seen it
        if not isinstance(node.this, exp.Identifier):
            raise Rejected("table", "only plain table names are allowed in FROM")
        name = _folded(node.this)
        schema = node.args.get("db")
        if schema is None and name in _visible_ctes(node):
            continue
        table = TableRef(
            schema=_folded(schema) if schema is not None else context.default_schema, name=name
        )
        # One message for both cases, so it can't be used to find out which tables exist.
        if node.args.get("catalog") is not None or not context.permits(table):
            raise Rejected("table", f"unknown table, or not permitted: {table}")
        found.add(table)
    return frozenset(found)


def _folded(identifier: exp.Expression) -> str:
    """Postgres lowercases names unless they are quoted."""
    quoted = bool(identifier.args.get("quoted"))
    return identifier.name if quoted else identifier.name.lower()


def _visible_ctes(table: exp.Expression) -> Iterator[str]:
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
                        yield _folded(cte.args["alias"].this)
                    break
                yield _folded(cte.args["alias"].this)
        else:
            with_clause = parent.args.get("with_")
            if with_clause is not None and with_clause is not node:
                for cte in with_clause.expressions:
                    yield _folded(cte.args["alias"].this)
        node = parent


def check_columns(statement: exp.Expression, context: GuardContext) -> None:
    """Reject unknown and ambiguous columns, including whole-row references like `to_json(c)`."""
    permitted: dict[str, dict[str, dict[str, str]]] = {}
    for table, columns in context.tables.items():
        if context.permits(table):
            permitted.setdefault(table.schema_, {})[table.name] = dict(columns)
    schema: dict[str, object] = {**permitted}
    try:
        qualified = qualify(
            statement.copy(),
            schema=schema,
            dialect=DIALECT,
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
