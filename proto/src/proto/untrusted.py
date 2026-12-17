"""Text from a customer's database inside a prompt (LLD 12.4)."""

import re

TAG = re.compile(r"<(?=/?\s*untrusted)", re.IGNORECASE)


def neutralise(text: str) -> str:
    """Make sure the text can't close the <untrusted> block it is put in."""
    return TAG.sub("&lt;", text)
