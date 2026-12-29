"""Answer questions about the database itself, without a query on it (LLD 9.10)."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel, Field

from dbsay.guard import GuardContext
from dbsay.llm import LLMClient, QuestionBudget
from dbsay.models import TableRef
from dbsay.prompts import load_prompt
from dbsay.retrieval.context import estimate_tokens
from dbsay.security.untrusted import one_line, wrap_untrusted
from dbsay.tools.schema_lookup import TableDetails, visible_links

STRUCTURE_VERSION = 1
MAX_TABLES = 12
MAX_FOLLOW_UPS = 3
MAX_COLUMNS = 60
MAX_DESCRIPTION = 300
MAX_COMMENT = 100
MAX_NAMES = 200
# An answer of 120 words needs less than SQL does, and the whole schema would use up a rate limit.
MAX_TOKENS = 3_000
SHARE_WITH_COLUMNS = 0.6  # the rest is for the other tables, so that an overview knows them

# Only a question with one of these words costs the extra model call. A question about the
# structure without any of them goes on as a data question, as every question did before.
CUES = re.compile(
    r"\b(overview|structure|schemas?|diagram|tables?|collections?|columns?|fields?|describe"
    r"|databases?|relat(?:ed|es?|ionships?)|connect(?:ed|s|ions?)?|link(?:s|ed)?"
    r"|(?:primary|foreign) keys?|(?:what|which|kinds? of) data|what can (?:i|we) ask)\b",
    re.IGNORECASE,
)


class StructureReply(BaseModel):
    about_structure: bool
    answer: str = ""
    tables: list[str] = Field(default_factory=list)
    follow_ups: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class SchemaAnswer:
    """An answer written from the stored schema. `tables` are ones the caller may see."""

    standalone_question: str
    text: str
    tables: tuple[TableRef, ...]
    follow_ups: tuple[str, ...]
    trace_id: str | None = None


def may_be_about_structure(question: str) -> bool:
    return CUES.search(question) is not None


def answer_structure(
    client: LLMClient,
    question: str,
    tables: Sequence[TableDetails],
    context: GuardContext,
    budget: QuestionBudget,
    max_tokens: int,
    model: str | None = None,
) -> SchemaAnswer | None:
    """Return an answer, or None if the question is about the data.

    `tables` come in the order they matter. Tables the caller may not see are left out.
    """
    permitted = [details for details in tables if context.permits(details.table.ref)]
    if not permitted:
        return None
    schema, not_shown = _describe_all(permitted, context, min(max_tokens, MAX_TOKENS))
    message = load_prompt("structure", STRUCTURE_VERSION).message(
        "user", question=question, schema=wrap_untrusted(schema), not_shown=not_shown
    )
    reply = client.complete([message], budget=budget, response_schema=StructureReply, model=model)
    assert isinstance(reply.parsed, StructureReply)  # noqa: S101 - the client checked it
    text = reply.parsed.answer.strip()
    if not reply.parsed.about_structure or not text:
        return None
    known = {str(details.table.ref).casefold(): details.table.ref for details in permitted}
    named = (known.get(name.strip().casefold()) for name in reply.parsed.tables)
    follow_ups = (one_line(item) for item in reply.parsed.follow_ups)
    return SchemaAnswer(
        standalone_question=question,
        text=text,
        tables=tuple(dict.fromkeys(ref for ref in named if ref is not None))[:MAX_TABLES],
        follow_ups=tuple(dict.fromkeys(filter(None, follow_ups)))[:MAX_FOLLOW_UPS],
    )


def _describe_all(
    tables: Sequence[TableDetails], context: GuardContext, max_tokens: int
) -> tuple[str, int]:
    """Tables with their columns, then without them, then names only, then a count of the rest.

    The first table always has its columns, however many there are.
    """
    lines = [f"Tables in total: {len(tables)}"]
    names: list[str] = []
    used = 0
    for details in tables:
        for with_columns, share in ((True, SHARE_WITH_COLUMNS), (False, 1.0)):
            text = _describe(details, context, with_columns)
            cost = estimate_tokens(text)
            if used == 0 or used + cost <= max_tokens * share:
                lines.append(text)
                used += cost
                break
        else:
            names.append(str(details.table.ref))
    if names:
        lines.append(f"Tables by name only: {', '.join(names[:MAX_NAMES])}")
    return "\n\n".join(lines), max(0, len(names) - MAX_NAMES)


def _describe(details: TableDetails, context: GuardContext, with_columns: bool) -> str:
    """Names, types, comments and links. Never a column's values, unlike `describe_table`:
    the reader of this answer asked how the database is built, not what is in it."""
    table = details.table
    known = table.row_estimate is not None and table.row_estimate >= 0  # -1: never counted
    rows = f", about {table.row_estimate:,} rows" if known else ""
    about = details.description or table.comment
    lines = [f"{table.ref} ({table.kind}{rows})"]
    if about:
        lines.append(f"About: {one_line(about, MAX_DESCRIPTION)}")
    if with_columns:
        lines.append(f"Columns: {_columns(details)}")
    elif personal := [name for name, found in details.profiles.items() if found.pii != "none"]:
        lines.append(f"Columns with personal data: {', '.join(personal[:MAX_COLUMNS])}")
    for link in visible_links(details, context):
        source, target = ", ".join(link.source_columns), ", ".join(link.target_columns)
        lines.append(f"Link: {link.source}({source}) -> {link.target}({target})")
    return "\n".join(lines)


def _columns(details: TableDetails) -> str:
    table = details.table
    columns = []
    for column in table.columns[:MAX_COLUMNS]:
        profile = details.profiles.get(column.name)
        notes = [column.data_type]
        if column.name in table.primary_key:
            notes.append("primary key")
        if profile is not None and profile.pii != "none":
            notes.append("personal data")
        if column.comment:
            notes.append(one_line(column.comment, MAX_COMMENT))
        columns.append(f"{column.name} ({', '.join(notes)})")
    if len(table.columns) > MAX_COLUMNS:
        columns.append(f"and {len(table.columns) - MAX_COLUMNS} more")
    return "; ".join(columns)
