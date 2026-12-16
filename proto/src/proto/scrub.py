"""Remove data values from database errors before they reach a model, a log or a trace (LLD 12.2).

Table and column names stay, because the model needs them to fix the query. The rules are for
Postgres messages. MySQL puts names in single quotes, so P1-19 needs its own.
"""

import re

KEY_DETAIL = re.compile(r"^DETAIL:\s+Key \((?P<columns>.*?)\)=\(.*\)(?P<rest>[^)]*)$")
CARET = re.compile(r"^\s*\^\s*$")

# Order matters: whole quoted values go first, so the later patterns only see what's left.
VALUES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r'(?<=: )".*"'), '"<str>"'),
    (re.compile(r'(?<=\bvalue )".*?"(?= |$)'), '"<str>"'),
    (re.compile(r"'(?:[^']|'')*'"), "'<str>'"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "<email>"),
    (re.compile(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.])"), "<ip>"),
    (re.compile(r"(?<![\w:])(?:[0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{1,4}(?![\w:])"), "<ip>"),
    (re.compile(r"(?<!\w)\+?\(?\d{2,4}\)?(?:[ .-]\d{2,4}){2,}(?!\w)"), "<phone>"),
    (re.compile(r"(?<!\w)\d{5,}(?!\w)"), "<num>"),
)


def scrub(message: str) -> str:
    """Return the message with data values replaced and value-carrying lines dropped."""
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
    for pattern, replacement in VALUES:
        line = pattern.sub(replacement, line)
    return line
