"""Remove data values from database errors before they reach a model, a log or a trace (LLD 12.2).

Table and column names stay, because the model needs them to fix the query. Postgres puts names in
double quotes and mostly says what a quoted text is. MySQL puts names and values alike in single
quotes and doesn't escape a quote inside them, so its messages are matched whole.
"""

import re

from dbsay.models import Dialect

KEY_DETAIL = re.compile(r"^DETAIL:\s+Key \((?P<columns>.*?)\)=\(.*\)(?P<rest>[^)]*)$")
CARET = re.compile(r"^\s*\^\s*$")

# Order matters: whole quoted values go first, so BARE only sees what's left.
POSTGRES_QUOTED: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r'(?<=: )".*"'), '"<str>"'),
    (re.compile(r'(?<=\bvalue )".*?"(?= |$)'), '"<str>"'),
    (re.compile(r"'(?:[^']|'')*'"), "'<str>'"),
)
BARE: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "<email>"),
    (re.compile(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.])"), "<ip>"),
    (re.compile(r"(?<![\w:])(?:[0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{1,4}(?![\w:])"), "<ip>"),
    (re.compile(r"(?<!\w)\+?\(?\d{2,4}\)?(?:[ .-]\d{2,4}){2,}(?!\w)"), "<phone>"),
    (re.compile(r"(?<!\w)\d{5,}(?!\w)"), "<num>"),
)

NAME = r"'[^']*'"
# MySQL messages with a quoted name worth keeping. Only the `value` part is replaced. It is greedy,
# because a value can contain quotes: Duplicate entry 'O'Neil' for key 'customer.name'.
MYSQL_MESSAGES: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.DOTALL)
    for pattern in (
        rf"Unknown column '.*' in {NAME}",
        rf"Column {NAME} in .{{1,40}} is ambiguous",
        rf"Column {NAME} cannot be null",
        rf"Table {NAME} doesn't exist",
        rf"Unknown (?:table|database) {NAME}(?: in .{{1,40}})?",
        rf"Not unique table/alias: {NAME}",
        rf"Duplicate column name {NAME}",
        rf"Key {NAME} doesn't exist in table {NAME}",
        rf"Field {NAME} doesn't have a default value",
        rf"Expression #\d+ of .{{1,40}} is not in GROUP BY clause and contains nonaggregated column"
        rf" {NAME} which .*",
        rf"In aggregated query without GROUP BY, expression #\d+ of .{{1,40}} contains"
        rf" nonaggregated column {NAME}; .*",
        rf"COLLATION {NAME} is not valid for CHARACTER SET {NAME}",
        rf"Incorrect parameter count in the call to native function {NAME}",
        rf"(?:Data too long|Out of range value|Data truncated) for column {NAME} at row \d+",
        rf"Check constraint {NAME} is violated\.",
        r'Invalid JSON text in argument \d+ to function \w+: "[^"]*" at position \d+\.',
        rf"Duplicate entry (?P<value>'.*') for key {NAME}",
        rf"Incorrect .{{1,40}} value: (?P<value>'.*') for column {NAME} at row \d+",
        rf".{{1,60}} command denied to user (?P<value>'.*') for (?:table|routine) {NAME}",
    )
)
# Not after a letter, so that the one in "can't" doesn't count.
MYSQL_QUOTED = re.compile(r"""(?<!\w)['"].*""", re.DOTALL)


def scrub(message: str, dialect: Dialect = "postgres") -> str:
    """Return the message with data values replaced and value-carrying lines dropped."""
    if dialect == "mysql":
        return _replace(BARE, _scrub_mysql_quotes(message))
    lines = [_scrub_line(line) for line in message.splitlines()]
    return "\n".join(line for line in lines if line)


def _scrub_line(line: str) -> str | None:
    key = KEY_DETAIL.match(line)
    if key:
        return f"DETAIL: Key ({key['columns']})=(<redacted>){key['rest']}"
    # LINE repeats the SQL and can cut a literal in half, which hides it from the patterns below.
    # "DETAIL: Failing row contains (...)" prints the whole row.
    if line.startswith(("LINE ", "DETAIL:", "CONTEXT:")) or CARET.match(line):
        return None
    return _replace(BARE, _replace(POSTGRES_QUOTED, line))


def _scrub_mysql_quotes(message: str) -> str:
    for pattern in MYSQL_MESSAGES:
        match = pattern.fullmatch(message)
        if match is None:
            continue
        if "value" not in pattern.groupindex:
            return message
        start, end = match.span("value")
        return f"{message[:start]}'<str>'{message[end:]}"
    # Unknown message, or one the server cut short at 512 bytes, perhaps inside a value. Nothing
    # says where the value ends, so drop the rest.
    return MYSQL_QUOTED.sub("'<str>'", message)


def _replace(patterns: tuple[tuple[re.Pattern[str], str], ...], text: str) -> str:
    for pattern, replacement in patterns:
        text = pattern.sub(replacement, text)
    return text
