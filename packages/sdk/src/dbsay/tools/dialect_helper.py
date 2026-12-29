"""dialect_help: short notes on how one database writes common things."""

from collections.abc import Sequence
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, TypeAdapter

from dbsay.models import Dialect, Frozen
from dbsay.tools.base import Tool, echo
from dbsay.tools.search import Ranker, keyword_rank

DATA = Path(__file__).parent / "data"
MAX_ENTRIES = 2
EXAMPLE_TABLES = (
    "The examples use made-up tables (customers, orders, order_items, products, employees)."
    " Put in the real ones."
)
EXAMPLE_COLLECTIONS = (
    "The examples use made-up collections (customers, orders with an items array, products,"
    " employees). Put in the real ones."
)


class DialectEntry(Frozen):
    """`keywords` are other words for the topic, for the search only."""

    topic: str
    keywords: str = ""
    sql: str
    notes: str = ""


class DialectArguments(BaseModel):
    topic: str = Field(description="What you want to write, like 'percentiles'")


def load_dialect_help(dialect: Dialect) -> list[DialectEntry]:
    text = (DATA / f"dialect_{dialect}.yaml").read_text(encoding="utf-8")
    return TypeAdapter(list[DialectEntry]).validate_python(yaml.safe_load(text))


def example_note(dialect: Dialect) -> str:
    return EXAMPLE_COLLECTIONS if dialect == "mongodb" else EXAMPLE_TABLES


def dialect_help(
    dialect: Dialect, entries: Sequence[DialectEntry] | None = None, rank: Ranker = keyword_rank
) -> Tool[DialectArguments]:
    library = load_dialect_help(dialect) if entries is None else list(entries)
    texts = [f"{entry.topic} {entry.keywords}" for entry in library]
    topics = ", ".join(entry.topic for entry in library)

    def answer(arguments: DialectArguments) -> str:
        best = rank(arguments.topic, texts)[:MAX_ENTRIES]
        if not best:
            return f"nothing about {echo(arguments.topic)!r}. Topics: {topics}"
        return "\n\n".join(
            [example_note(dialect), *(_describe(library[position]) for position in best)]
        )

    return Tool(
        name="dialect_help",
        description=f"How to write something in this database. Topics: {topics}.",
        arguments=DialectArguments,
        answer=answer,
    )


def _describe(entry: DialectEntry) -> str:
    notes = f"\nnotes: {entry.notes.strip()}" if entry.notes else ""
    return f"{entry.topic}:\n{entry.sql.strip()}{notes}"
