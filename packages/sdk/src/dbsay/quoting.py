"""Quote names for SQL that this package writes itself."""

from typing import Literal

QUOTES: dict[str, str] = {"postgres": '"', "mysql": "`"}


def quote_identifier(name: str, dialect: Literal["postgres", "mysql"]) -> str:
    quote = QUOTES[dialect]
    return f"{quote}{name.replace(quote, quote * 2)}{quote}"
