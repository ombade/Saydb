"""lookup_glossary: what a business term means here."""

import difflib
from collections.abc import Iterable

from pydantic import BaseModel, Field

from dbsay.models import Frozen
from dbsay.security.untrusted import one_line, wrap_untrusted
from dbsay.tools.base import Tool, echo

MAX_CLOSE_TERMS = 3


class GlossaryTerm(Frozen):
    """`sql_hint` is an example condition, like `last_login_at >= now() - interval '30 days'`."""

    term: str
    synonyms: tuple[str, ...] = ()
    definition: str
    sql_hint: str | None = None


class GlossaryArguments(BaseModel):
    term: str = Field(description="One business term, like 'active customer'")


def lookup_glossary(terms: Iterable[GlossaryTerm]) -> Tool[GlossaryArguments]:
    """`terms` has to be limited to what this caller may see. Nothing is filtered here."""
    by_name: dict[str, list[GlossaryTerm]] = {}
    for term in terms:
        for name in dict.fromkeys(map(_fold, (term.term, *term.synonyms))):
            by_name.setdefault(name, []).append(term)

    def answer(arguments: GlossaryArguments) -> str:
        wanted = _fold(arguments.term)
        if wanted in by_name:
            return _wrapped(by_name[wanted])
        close = difflib.get_close_matches(wanted, by_name, n=MAX_CLOSE_TERMS, cutoff=0.75)
        message = f"the glossary has no term {echo(arguments.term)!r}"
        if not close:
            return message
        similar = dict.fromkeys(term for name in close for term in by_name[name])
        return f"{message}. The closest ones:\n{_wrapped(similar)}"

    return Tool(
        name="lookup_glossary",
        description="How this company defines a business term, by its name or a synonym.",
        arguments=GlossaryArguments,
        answer=answer,
    )


def describe_term(term: GlossaryTerm) -> str:
    """Write a term out as text, without the untrusted wrapper."""
    names = term.term + (f" (also: {', '.join(term.synonyms)})" if term.synonyms else "")
    lines = [one_line(f"{names}: {term.definition}")]
    if term.sql_hint:
        lines.append(f"  in SQL: {one_line(term.sql_hint)}")
    return "\n".join(lines)


def _wrapped(terms: Iterable[GlossaryTerm]) -> str:
    return wrap_untrusted("\n".join(map(describe_term, terms)))


def _fold(name: str) -> str:
    return one_line(name).casefold()
