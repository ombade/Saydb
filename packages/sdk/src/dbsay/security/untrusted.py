"""Mark text from a customer's database as data for the model (LLD 12.4).

This lowers the risk of prompt injection, it doesn't remove it. The guard and the read-only
credential are what protect the database.
"""

import re

TAG = re.compile(r"<(?=[\s/]*untrusted)", re.IGNORECASE)


def neutralise(text: str) -> str:
    """Return the text so that it can't open or close an untrusted block."""
    return TAG.sub("&lt;", text)


def wrap_untrusted(text: str) -> str:
    return f"<untrusted>\n{neutralise(text)}\n</untrusted>"


def one_line(text: str, max_length: int | None = None) -> str:
    """Collapse whitespace, so a comment can't pass for a line of its own, and cut long text."""
    line = " ".join(text.split())
    if max_length is None or len(line) <= max_length:
        return line
    return f"{line[: max_length - 3]}..."
