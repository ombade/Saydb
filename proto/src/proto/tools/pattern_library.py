"""find_patterns: known-good shapes for queries that are easy to get wrong."""

from collections.abc import Sequence

import yaml
from pydantic import BaseModel, Field, TypeAdapter

from proto.ingest.models import Frozen
from proto.tools.base import Tool, echo
from proto.tools.dialect_helper import DATA, EXAMPLE_TABLES
from proto.tools.search import Ranker, keyword_rank

MAX_PATTERNS = 2


class Pattern(Frozen):
    name: str
    when: str
    sql: str
    pitfalls: tuple[str, ...] = ()

    @property
    def search_text(self) -> str:
        """What a search should look at. The SQL would only add noise."""
        return f"{self.name}. {self.when}"


class PatternArguments(BaseModel):
    need: str = Field(description="What the query has to do, like 'share of total per category'")


def load_patterns() -> list[Pattern]:
    text = (DATA / "patterns.yaml").read_text(encoding="utf-8")
    return TypeAdapter(list[Pattern]).validate_python(yaml.safe_load(text))


def find_patterns(
    patterns: Sequence[Pattern] | None = None, rank: Ranker = keyword_rank
) -> Tool[PatternArguments]:
    """Search the built-in patterns, or the given ones, with any ranking function."""
    library = load_patterns() if patterns is None else list(patterns)
    texts = [pattern.search_text for pattern in library]
    names = ", ".join(pattern.name for pattern in library)

    def answer(arguments: PatternArguments) -> str:
        best = rank(arguments.need, texts)[:MAX_PATTERNS]
        if not best:
            return f"no pattern for {echo(arguments.need)!r}. Patterns: {names}"
        found = (describe_pattern(library[position]) for position in best)
        return "\n\n".join([EXAMPLE_TABLES, *found])

    return Tool(
        name="find_patterns",
        description=(
            "Query templates for things that are easy to get wrong, such as top N per group,"
            " double counting, retention or streaks."
        ),
        arguments=PatternArguments,
        answer=answer,
    )


def describe_pattern(pattern: Pattern) -> str:
    lines = [f"{pattern.name}: {pattern.when.strip()}", pattern.sql.strip()]
    return "\n".join(lines + [f"- {pitfall}" for pitfall in pattern.pitfalls])
