"""MySQL rules for places where the server and sqlglot read the same text differently."""

import re

from sqlglot import exp

from proto.guard.models import Rejected

# Literals, quoted names and comments, split the way the MySQL server splits them.
LEXEME = re.compile(
    r"""
      (?P<string> '(?:[^'\\]|\\.|'')*+' | "(?:[^"\\]|\\.|"")*+" )
    | (?P<name> `(?:[^`]|``)*+` )
    | (?P<executable> /\*[Mm]?! )
    | (?P<hint> /\*\+ )
    | (?P<comment> /\*.*?\*/ | \#[^\n]* | --(?=[\x00-\x20\x7f]|\Z)[^\n]* )
    """,
    re.DOTALL | re.VERBOSE,
)
# sqlglot can't parse these, which would be reported as a syntax error.
OTHER_STATEMENTS = re.compile(r"\s*(load|handler|do|xa|import|help)\b", re.IGNORECASE)
INTO_TARGET = re.compile(r"\binto\s*(?:outfile\b|dumpfile\b|@)", re.IGNORECASE)
# MySQL 8.4 reads `!!a` as `!a` and refuses `a=!b`. sqlglot reads both as written.
JOINED_OPERATORS = re.compile(r"[=<>!]!")
NUMBER = re.compile(r"(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?", re.IGNORECASE)

# sqlglot also accepts clauses from other databases here. Its MySQL generator drops some of them
# (SORT BY) and rewrites others into a different query after the checks (FULL JOIN, QUALIFY).
CLAUSES: dict[type[exp.Expression], frozenset[str]] = {
    exp.Select: frozenset(
        {
            "with_",
            "expressions",
            "distinct",
            "operation_modifiers",
            "from_",
            "joins",
            "laterals",
            "where",
            "group",
            "having",
            "windows",
            "order",
            "limit",
            "offset",
        }
    ),
    exp.Subquery: frozenset(
        {"this", "alias", "with_", "joins", "laterals", "order", "limit", "offset"}
    ),
    exp.Table: frozenset({"this", "alias", "db", "catalog", "joins", "laterals", "hints"}),
    exp.Join: frozenset({"this", "on", "using", "side", "kind", "method"}),
    exp.Limit: frozenset({"expression"}),
    exp.Distinct: frozenset({"expressions"}),
}
JOIN_WORDS = frozenset(
    {"", "LEFT", "RIGHT", "INNER", "CROSS", "OUTER", "NATURAL", "STRAIGHT_JOIN", "STRAIGHT"}
)
# These two work against the limits: one counts every row despite LIMIT, one jumps ahead of writes.
DENIED_MODIFIERS = frozenset({"SQL_CALC_FOUND_ROWS", "HIGH_PRIORITY"})
# MySQL rounds `interval 2.5 day` to 3 days and cuts `interval '2.5' day` to 2. sqlglot reads both
# as the second. Fractions of a second are kept either way.
WHOLE_UNITS = frozenset({"MINUTE", "HOUR", "DAY", "WEEK", "MONTH", "QUARTER", "YEAR"})
PREDICATES = (exp.Like, exp.RegexpLike, exp.In, exp.Between, exp.JSONArrayContains)
COMPARISONS = (exp.GT, exp.GTE, exp.LT, exp.LTE)


def check_text(sql: str) -> None:
    """Reject what only shows in the text, because sqlglot drops it or can't parse it."""
    code = _without_literals(sql)
    other = OTHER_STATEMENTS.match(code)
    if other:
        raise Rejected("statement_type", f"{other[1].upper()} statements are not allowed")
    if INTO_TARGET.search(code):
        raise Rejected("blocked_clause", "SELECT ... INTO a file or a variable is not allowed")
    if JOINED_OPERATORS.search(code):
        raise Rejected("parse", "put a space or a bracket before the ! operator, or use NOT")


def check_variables(sql: str) -> None:
    # Outside literals, quoted names and comments, MySQL uses @ only for variables.
    if "@" in _without_literals(sql):
        raise Rejected("function", "variables such as @name and @@setting are not allowed")


def _without_literals(sql: str) -> str:
    """Return the text with literals and quoted names emptied and comments blanked out."""

    def blank(match: re.Match[str]) -> str:
        if match["executable"]:
            raise Rejected("blocked_clause", "/*! ... */ comments are run as SQL by the server")
        if match["hint"]:
            raise Rejected("blocked_clause", "optimizer hints (/*+ ... */) are not allowed")
        if match["comment"]:
            return " "
        return "''" if match["string"] else "``"

    return LEXEME.sub(blank, sql)


def check_syntax(statement: exp.Expression) -> None:
    """Reject syntax that sqlglot accepts but MySQL doesn't have, or reads another way."""
    for node in statement.walk():
        known = CLAUSES.get(type(node))  # type: ignore[arg-type]
        if known is not None:
            extra = [key for key, value in node.args.items() if value and key not in known]
            if extra:
                raise Rejected("parse", f"the {_clause_name(extra[0])} clause is not supported")
        if isinstance(node, exp.Join):
            words = {str(node.args.get(key) or "").upper() for key in ("side", "kind", "method")}
            if not words <= JOIN_WORDS:
                raise Rejected("parse", f"MySQL has no {' '.join(sorted(words)).strip()} JOIN")
        elif isinstance(node, exp.Select):
            modifiers = {str(word).upper() for word in node.args.get("operation_modifiers") or []}
            if modifiers & DENIED_MODIFIERS:
                name = min(modifiers & DENIED_MODIFIERS)
                raise Rejected("blocked_clause", f"{name} is not allowed")
        elif isinstance(node, exp.Literal):
            # sqlglot reads the column name 5e as a number, so the column check would miss it.
            if not node.is_string and not NUMBER.fullmatch(node.name):
                raise Rejected("parse", f"{node.name} is not a number; quote it if it is a name")
        elif isinstance(node, exp.Limit):
            # The row cap would otherwise have to wrap the query, and MySQL refuses a derived
            # table with two columns of the same name.
            count = node.expression
            if not isinstance(count, exp.Literal) or count.is_string or not count.name.isdecimal():
                raise Rejected("parse", "LIMIT takes a plain number in MySQL")
        elif isinstance(node, exp.Fetch):
            raise Rejected("parse", "MySQL has no FETCH FIRST clause; use LIMIT")
        elif isinstance(node, exp.NullSafeEQ) and isinstance(node.expression.unnest(), COMPARISONS):
            # `a <=> b < c` is `(a <=> b) < c` in MySQL. sqlglot binds < first, and puts in
            # brackets that can't be told from the writer's own.
            raise Rejected("parse", "<=> can't be followed by < or >; use = and IS NULL instead")
        elif isinstance(node, PREDICATES) and _is_between(node.this):
            # `a between b and c like d` is `a between b and (c like d)` in MySQL.
            raise Rejected("parse", "write the test after a BETWEEN as a condition of its own")
        elif "unit" in node.args:
            _check_interval(node)


def _is_between(node: exp.Expr) -> bool:
    # sqlglot adds brackets to NOT BETWEEN here, so they don't show what the writer meant.
    negated = node.unnest()
    return isinstance(negated.this if isinstance(negated, exp.Not) else node, exp.Between)


def _check_interval(node: exp.Expr) -> None:
    amount = node.this if isinstance(node, exp.Interval) else node.expression
    if isinstance(amount, exp.Neg):
        amount = amount.this
    if (
        isinstance(amount, exp.Literal)
        and "." in amount.name
        and node.text("unit").upper() in WHOLE_UNITS
    ):
        raise Rejected("parse", f"an INTERVAL in {node.text('unit').upper()}s takes a whole number")


def _clause_name(key: str) -> str:
    return key.strip("_").replace("_", " ").upper()


def drop_dual(statement: exp.Expression) -> None:
    """Remove `FROM dual`. It stands for no table, and quoted it would be a real table's name."""
    for select in statement.find_all(exp.Select):
        source = select.args.get("from_")
        table = source.this if source is not None else None
        if (
            isinstance(table, exp.Table)
            and isinstance(table.this, exp.Identifier)
            and table.name.lower() == "dual"
            and not table.this.args.get("quoted")
            and not any(value for key, value in table.args.items() if key != "this")
            and not select.args.get("joins")
        ):
            select.set("from_", None)


def add_brackets(statement: exp.Expr) -> None:
    """Add the brackets sqlglot leaves out when it writes a condition inside another one.

    It writes `a not in (1) = b` as `NOT a IN (1) = b`, which means `NOT (a IN (1) = b)`, and
    `a = b sounds like c` as `a = SOUNDEX(b) = SOUNDEX(c)`.
    """
    for node in list(statement.find_all(exp.Not, exp.EQ)):
        sounds_like = isinstance(node.this, exp.Soundex) and node.arg_key == "expression"
        if (
            (isinstance(node, exp.Not) or sounds_like)
            and isinstance(node.parent, (exp.Binary, exp.Between, exp.In))
            and not isinstance(node.parent, exp.Connector)
        ):
            node.replace(exp.paren(node.copy(), copy=False))


def fold_column_names(statement: exp.Expression) -> None:
    """Lowercase column names and column aliases, which MySQL compares without case.

    Table names and table aliases keep their case: on a Linux server `F.title` doesn't find
    `film f`.
    """
    for identifier in list(statement.find_all(exp.Identifier)):
        parent = identifier.parent
        is_table_part = (
            isinstance(parent, exp.Table)
            or (isinstance(parent, exp.Column) and identifier.arg_key != "this")
            or (isinstance(parent, exp.TableAlias) and identifier.arg_key == "this")
        )
        if not is_table_part:
            identifier.set("this", identifier.name.lower())
