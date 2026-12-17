"""The five tools the model can use while it writes a query (PRD 6.4, LLD 9.6)."""

from collections.abc import Iterable

from dbsay.guard import GuardContext

from proto.tools.base import Tool, Toolbox
from proto.tools.dialect_helper import dialect_help
from proto.tools.glossary_lookup import GlossaryTerm, lookup_glossary
from proto.tools.pattern_library import Pattern, find_patterns, load_patterns
from proto.tools.schema_lookup import SchemaCatalog, TableDetails, lookup_schema
from proto.tools.search import Ranker, keyword_rank
from proto.tools.validate_tool import validate_sql

__all__ = [
    "GlossaryTerm",
    "Pattern",
    "Ranker",
    "SchemaCatalog",
    "TableDetails",
    "Tool",
    "Toolbox",
    "build_toolbox",
    "dialect_help",
    "find_patterns",
    "keyword_rank",
    "load_patterns",
    "lookup_glossary",
    "lookup_schema",
    "validate_sql",
]


def build_toolbox(
    context: GuardContext,
    catalog: SchemaCatalog,
    glossary: Iterable[GlossaryTerm] = (),
    *,
    rank_patterns: Ranker = keyword_rank,
) -> Toolbox:
    """All five tools for one caller. `glossary` has to be limited to what the caller may see."""
    return Toolbox(
        [
            validate_sql(context),
            lookup_schema(context, catalog),
            lookup_glossary(glossary),
            dialect_help(context.dialect),
            find_patterns(rank=rank_patterns),
        ]
    )
