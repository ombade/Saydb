"""The five tools the model can use while it writes a query (PRD 6.4, LLD 9.6)."""

from collections.abc import Iterable

from dbsay.guard import GuardContext
from dbsay.models import GlossaryTerm
from dbsay.tools.base import Tool, Toolbox
from dbsay.tools.dialect_helper import dialect_help
from dbsay.tools.glossary_lookup import lookup_glossary
from dbsay.tools.pattern_library import Pattern, find_patterns, load_patterns
from dbsay.tools.schema_lookup import SchemaCatalog, TableDetails, lookup_schema
from dbsay.tools.search import Ranker, keyword_rank
from dbsay.tools.validate_tool import validate_pipeline, validate_sql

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
    "validate_pipeline",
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
    is_mongodb = context.dialect == "mongodb"
    return Toolbox(
        [
            validate_pipeline(context) if is_mongodb else validate_sql(context),
            lookup_schema(context, catalog),
            lookup_glossary(glossary, context.dialect),
            dialect_help(context.dialect),
            find_patterns(rank=rank_patterns, dialect=context.dialect),
        ]
    )
