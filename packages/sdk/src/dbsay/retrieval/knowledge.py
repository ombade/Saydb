"""Find the business terms, approved queries and patterns that fit a question (LLD 9.3)."""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

import sqlglot
from sqlglot import exp

from dbsay.embeddings.base import Embedder, Vectors
from dbsay.errors import GuardRejected, NotFound
from dbsay.guard import GuardContext, check
from dbsay.ids import new_id
from dbsay.models import GlossaryTerm, TableRef, VerifiedQuery
from dbsay.observability.trace import Trace
from dbsay.pipeline.generate import Example
from dbsay.store.base import StateStore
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
        self.set_glossary(glossary)
        self.set_examples(examples)
        self._patterns = load_patterns() if patterns is None else list(patterns)
        self._pattern_vectors = embedder.embed_documents(
            [pattern.search_text for pattern in self._patterns]
        )

    def set_glossary(self, glossary: Sequence[GlossaryTerm]) -> None:
        """Replace the terms. They are embedded again, which is cheap for a few hundred."""
        self._glossary = list(glossary)
        self._term_vectors = self._embedder.embed_documents(
            [f"{', '.join((term.term, *term.synonyms))}: {term.definition}" for term in glossary]
        )

    def set_examples(self, examples: Sequence[Example]) -> None:
        self._examples = list(examples)
        self._example_vectors = self._embedder.embed_documents([item.question for item in examples])

    def terms_for(self, context: GuardContext) -> list[GlossaryTerm]:
        """Return the terms this caller may see: those whose SQL uses permitted tables only."""
        return [term for term in self._glossary if term_permitted(term, context)]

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


def term_permitted(term: GlossaryTerm, context: GuardContext) -> bool:
    """Whether the caller may see a term: every table its SQL hint names must be visible."""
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
    On MongoDB a hint is any text, and the known collections that it names count.
    """
    if context.dialect == "mongodb":
        words = set(re.findall(r"[\w-]+", term.sql_hint or ""))
        return [table for table in context.tables if table.name in words]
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


class Curator:
    """Edits the glossary and verified queries of one connection, records feedback on answers,
    and promotes confirmed answers to verified queries.

    Every change goes to the store first, then into the knowledge base, so the next question
    sees it. `context` returns the guard context of the current schema, for all tables.
    """

    def __init__(
        self,
        store: StateStore,
        connection_id: str,
        knowledge: KnowledgeBase,
        context: Callable[[], GuardContext],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._store = store
        self._connection_id = connection_id
        self._knowledge = knowledge
        self._context = context
        self._clock = clock
        self._reload()

    def terms(self) -> list[GlossaryTerm]:
        return self._store.glossary(self._connection_id)

    def save_term(self, term: GlossaryTerm) -> None:
        """Add a term, or replace the one with the same name (case ignored)."""
        self._store.save_term(self._connection_id, term)
        self._reload()

    def remove_term(self, name: str) -> None:
        """Raises NotFound if there is no term by that name."""
        if not self._store.remove_term(self._connection_id, name):
            raise NotFound(f"there is no glossary term {name!r}", hint="List the terms first.")
        self._reload()

    def verified_queries(self) -> list[VerifiedQuery]:
        return self._store.verified_queries(self._connection_id)

    def save_verified_query(self, query: VerifiedQuery) -> VerifiedQuery:
        """Add or replace a verified query. Its SQL must pass the guard as a read.

        The tables are taken from the guard, not from the caller. Raises GuardRejected.
        """
        decision = check(query.sql, self._context())
        if decision.guarded is None or decision.guarded.kind != "read":
            reasons = "; ".join(decision.reasons) or "it is not a read"
            raise GuardRejected(f"a verified query must be a read the guard accepts: {reasons}")
        tables = tuple(sorted(decision.guarded.tables, key=str))
        saved = query.model_copy(update={"tables": tables})
        self._store.save_verified_query(self._connection_id, saved)
        self._reload()
        return saved

    def remove_verified_query(self, query_id: str) -> None:
        """Raises NotFound if there is no verified query with that id."""
        if not self._store.remove_verified_query(self._connection_id, query_id):
            raise NotFound(f"there is no verified query {query_id}")
        self._reload()

    def feedback(self, trace_id: str, correct: bool) -> Trace:
        """Record whether an answer was right. Giving it again replaces it. Raises NotFound."""
        trace = self._trace(trace_id).model_copy(update={"feedback": correct})
        self._store.save_trace(trace)
        return trace

    def promote(self, trace_id: str) -> VerifiedQuery:
        """Turn an answer marked correct into a verified query, so similar questions follow it.

        Raises NotFound unless the trace is an answer with positive feedback, and
        GuardRejected if its SQL no longer passes the guard.
        """
        trace = self._trace(trace_id)
        sql = answer_sql(trace)
        if trace.feedback is not True or sql is None:
            raise NotFound(
                f"trace {trace_id} is not an answer marked correct",
                hint="Mark the answer correct with feedback() first.",
            )
        query = VerifiedQuery(
            id=new_id(),
            question=trace.standalone_question or trace.question,
            sql=sql,
            source="user_feedback",
            last_confirmed_at=self._clock(),
        )
        return self.save_verified_query(query)

    def _trace(self, trace_id: str) -> Trace:
        trace = self._store.trace(trace_id)
        if trace is None or trace.connection_id != self._connection_id:
            raise NotFound(f"there is no trace {trace_id}")
        return trace

    def _reload(self) -> None:
        self._knowledge.set_glossary(self.terms())
        self._knowledge.set_examples(
            [Example(question=query.question, sql=query.sql) for query in self.verified_queries()]
        )


def answer_sql(trace: Trace) -> str | None:
    """The SQL that produced the answer: the last generate span's, if the question was answered."""
    if trace.outcome != "answer":
        return None
    for span in reversed(trace.spans):
        if span.name == "generate":
            sql = span.outputs.get("sql")
            return sql if isinstance(sql, str) else None
    return None
