"""Find the business terms, approved queries and patterns that fit a question (LLD 9.3)."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

import sqlglot
from sqlglot import exp

from dbsay.embeddings.base import Embedder, Vectors
from dbsay.guard import GuardContext, check
from dbsay.models import GlossaryTerm, TableRef
from dbsay.pipeline.generate import Example
from dbsay.tools import Pattern, load_patterns


@dataclass(frozen=True)
class KnowledgeConfig:
    """The thresholds are cosine similarities, so they belong to one embedding model."""

    top_terms: int = 5
    min_term_score: float = 0.7
    top_examples: int = 3
    min_example_score: float = 0.7
    top_patterns: int = 2
    min_pattern_score: float = 0.7


@dataclass(frozen=True)
class FoundKnowledge:
    """`needed_tables` are in the SQL of a term the question names, so the query needs them."""

    glossary: tuple[GlossaryTerm, ...]
    examples: tuple[Example, ...]
    patterns: tuple[Pattern, ...]
    needed_tables: tuple[TableRef, ...] = ()


class KnowledgeBase:
    """Holds a few hundred entries at most, so it embeds them once and keeps them in memory."""

    def __init__(
        self,
        embedder: Embedder,
        glossary: Sequence[GlossaryTerm] = (),
        examples: Sequence[Example] = (),
        patterns: Sequence[Pattern] | None = None,
        config: KnowledgeConfig | None = None,
    ) -> None:
        self._embedder = embedder
        self._config = config or KnowledgeConfig()
        self._glossary = list(glossary)
        self._examples = list(examples)
        self._patterns = load_patterns() if patterns is None else list(patterns)
        self._term_vectors = embedder.embed_documents(
            [f"{', '.join((term.term, *term.synonyms))}: {term.definition}" for term in glossary]
        )
        self._example_vectors = embedder.embed_documents([item.question for item in examples])
        self._pattern_vectors = embedder.embed_documents(
            [pattern.search_text for pattern in self._patterns]
        )

    def terms_for(self, context: GuardContext) -> list[GlossaryTerm]:
        """Return the terms this caller may see: those whose SQL uses permitted tables only."""
        return [term for term in self._glossary if _permitted(term, context)]

    def find(self, question: str, context: GuardContext) -> FoundKnowledge:
        config = self._config
        query = self._embedder.embed_query(question)
        visible = self.terms_for(context)
        # A term the question names always counts, whatever its score.
        named = [term for term in visible if _names(question, term)]
        similar = _closest(
            query, self._term_vectors, self._glossary, config.top_terms, config.min_term_score
        )
        terms = dict.fromkeys([*named, *(term for term in similar if term in visible)])
        examples = _closest(
            query,
            self._example_vectors,
            self._examples,
            len(self._examples),
            config.min_example_score,
        )
        allowed = (example for example in examples if check(example.sql, context).ok)
        return FoundKnowledge(
            glossary=tuple(terms)[: max(config.top_terms, len(named))],
            examples=tuple(allowed)[: config.top_examples],
            patterns=tuple(
                _closest(
                    query,
                    self._pattern_vectors,
                    self._patterns,
                    config.top_patterns,
                    config.min_pattern_score,
                )
            ),
            needed_tables=_needed(named, context),
        )


def _closest[Item](
    query: Vectors, vectors: Vectors, items: Sequence[Item], limit: int, threshold: float
) -> list[Item]:
    if not items:
        return []
    scores = vectors @ query
    ranked = sorted(range(len(items)), key=lambda position: -scores[position])
    return [items[position] for position in ranked[:limit] if scores[position] >= threshold]


def _names(question: str, term: GlossaryTerm) -> bool:
    """Whether the question has the term or a synonym in it, as whole words, also in plural."""
    return any(
        re.search(rf"\b{re.escape(name)}(?:e?s)?\b", question, re.IGNORECASE)
        for name in (term.term, *term.synonyms)
    )


def _permitted(term: GlossaryTerm, context: GuardContext) -> bool:
    if context.allowed_tables is None or not term.sql_hint:
        return True
    mentioned = _tables(term, context)
    # A hint whose tables can't be told is left out: it might name a hidden one.
    return bool(mentioned) and all(map(context.permits, mentioned))


def _needed(terms: Sequence[GlossaryTerm], context: GuardContext) -> tuple[TableRef, ...]:
    tables = dict.fromkeys(table for term in terms for table in _tables(term, context))
    return tuple(filter(context.permits, tables))


def _tables(term: GlossaryTerm, context: GuardContext) -> list[TableRef]:
    """Return the tables in the term's SQL, or nothing if it can't be read.

    Names are compared with their schema, so a hidden hr.staff doesn't pass for a visible
    public.staff. A column qualifier counts as a table; an alias then matches nothing.
    """
    try:
        hint = sqlglot.parse_one(term.sql_hint or "", read=context.dialect)
    except sqlglot.errors.SqlglotError:
        return []
    names = [(table.db, table.name) for table in hint.find_all(exp.Table)]
    names += [(column.db, column.table) for column in hint.find_all(exp.Column) if column.table]
    return list(
        dict.fromkeys(
            TableRef(schema=schema or context.default_schema, name=name) for schema, name in names
        )
    )
