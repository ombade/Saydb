"""Glossary terms, verified queries and feedback on answers (LLD 9.3, 15).

Everything is written to the platform store. Each question builds its knowledge base from the
store, so the next question already sees a change; nothing here keeps a copy.

Who does what:
- glossary: admins edit; members read the terms whose SQL hint names only tables they may see,
  the same rule retrieval applies.
- verified queries: admins only. The SQL must pass the guard as a read on today's schema, and the
  tables recorded with it come from the guard.
- feedback: the person who asked marks their own answer right or wrong. An admin can then
  promote an answer marked right to a verified query.
"""

import json
import re
from dataclasses import replace
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

import sqlglot
from dbsay.config import ExecutionConfig
from dbsay.errors import GuardRejected, IngestionIncomplete, NotFound
from dbsay.guard import GuardContext, check
from dbsay.ids import new_id
from dbsay.ingestion.pipeline import ready_version
from dbsay.models import GlossaryTerm, TableRef, VerifiedQuery
from dbsay.observability.trace import Trace
from dbsay.pipeline.orchestrator import Catalog
from dbsay.retrieval.knowledge import answer_sql, term_permitted
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Engine

from dbsay_api.audit import record_audit
from dbsay_api.auth.dependencies import Principal
from dbsay_api.connections.ask import stored_info
from dbsay_api.connections.records import get_connection
from dbsay_api.connections.schema import visible_tables
from dbsay_api.errors import AlreadyExists, InvalidRequest
from dbsay_api.platform_db import tenant_transaction
from dbsay_api.store import PostgresStateStore

Source = Literal["seed", "user_feedback"]
Name = Field(min_length=1, max_length=200)
Text = Field(min_length=1, max_length=2_000)
Synonym = Annotated[str, Field(min_length=1, max_length=200)]


class TermIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    term: str = Name
    synonyms: list[Synonym] = Field(default_factory=list, max_length=50)
    definition: str = Text
    sql_hint: str | None = Field(default=None, max_length=2_000)


class TermEdit(BaseModel):
    """Only the fields given change. A new `term` renames it."""

    model_config = ConfigDict(extra="forbid")

    term: str | None = Field(default=None, min_length=1, max_length=200)
    synonyms: list[Synonym] | None = Field(default=None, max_length=50)
    definition: str | None = Field(default=None, min_length=1, max_length=2_000)
    sql_hint: str | None = Field(default=None, max_length=2_000)


class TermOut(BaseModel):
    term: str
    synonyms: list[str]
    definition: str
    sql_hint: str | None
    last_confirmed_at: datetime | None


class QueryIn(BaseModel):
    """Either a question with its SQL, or the id of an answer marked right to promote."""

    model_config = ConfigDict(extra="forbid")

    question: str | None = Field(default=None, min_length=1, max_length=2_000)
    sql: str | None = Field(default=None, min_length=1, max_length=20_000)
    trace_id: str | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def _one_source(self) -> "QueryIn":
        written = self.question is not None and self.sql is not None
        if written == (self.trace_id is not None) or (self.question is None) != (self.sql is None):
            raise ValueError("give either question and sql, or trace_id")
        return self


class QueryOut(BaseModel):
    id: str
    question: str
    sql: str
    tables: list[str]
    source: str
    last_confirmed_at: datetime | None


class FeedbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trace_id: str = Field(min_length=1, max_length=64)
    correct: bool


class FeedbackOut(BaseModel):
    trace_id: str
    correct: bool


def list_terms(engine: Engine, principal: Principal, connection_id: str) -> list[TermOut]:
    """The terms this member may see. Raises NotFound."""
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        found = get_connection(connection, connection_id).id
        visible = visible_tables(connection, principal, found)
    store = PostgresStateStore(engine, principal.tenant_id)
    terms = store.glossary(found)
    if visible is None:
        return [_term_out(term) for term in terms]
    try:
        context = replace(
            _read_context(engine, principal, store, found), allowed_tables=_refs(visible)
        )
    except IngestionIncomplete:
        return []  # no schema yet, so no table is visible
    return [_term_out(term) for term in terms if term_permitted(term, context)]


def add_term(engine: Engine, principal: Principal, connection_id: str, new: TermIn) -> TermOut:
    """Raises NotFound, AlreadyExists for a name in use (case ignored), and InvalidRequest for
    a SQL hint that doesn't parse."""
    found, dialect = _connection(engine, principal, connection_id)
    store = PostgresStateStore(engine, principal.tenant_id)
    if _find_term(store.glossary(found), new.term) is not None:
        raise AlreadyExists(f"the glossary already has {new.term!r}", hint="Edit that term.")
    term = _checked(GlossaryTerm(**new.model_dump(), last_confirmed_at=_now()), dialect)
    store.save_term(found, term)
    _audit(engine, principal, "glossary.term_saved", found, {"term": term.term})
    return _term_out(term)


def edit_term(
    engine: Engine, principal: Principal, connection_id: str, name: str, edit: TermEdit
) -> TermOut:
    """Raises NotFound, AlreadyExists when renaming onto another term, and InvalidRequest."""
    found, dialect = _connection(engine, principal, connection_id)
    store = PostgresStateStore(engine, principal.tenant_id)
    terms = store.glossary(found)
    current = _find_term(terms, name)
    if current is None:
        raise NotFound(f"there is no glossary term {name!r}")
    changes = edit.model_dump(exclude_unset=True) | {"last_confirmed_at": _now()}
    term = _checked(current.model_copy(update=changes), dialect)
    renamed = term.term.casefold() != current.term.casefold()
    if renamed and _find_term(terms, term.term) is not None:
        raise AlreadyExists(f"the glossary already has {term.term!r}")
    if renamed:
        store.remove_term(found, current.term)
    store.save_term(found, term)
    _audit(engine, principal, "glossary.term_saved", found, {"term": term.term, "was": name})
    return _term_out(term)


def remove_term(engine: Engine, principal: Principal, connection_id: str, name: str) -> None:
    """Raises NotFound."""
    found, _ = _connection(engine, principal, connection_id)
    if not PostgresStateStore(engine, principal.tenant_id).remove_term(found, name):
        raise NotFound(f"there is no glossary term {name!r}")
    _audit(engine, principal, "glossary.term_removed", found, {"term": name})


def list_queries(engine: Engine, principal: Principal, connection_id: str) -> list[QueryOut]:
    found, _ = _connection(engine, principal, connection_id)
    queries = PostgresStateStore(engine, principal.tenant_id).verified_queries(found)
    return [_query_out(query) for query in queries]


def add_query(engine: Engine, principal: Principal, connection_id: str, new: QueryIn) -> QueryOut:
    """Save a question with SQL that somebody checked, or promote an answer marked right.

    Raises NotFound (also for a trace that isn't an answer marked right), GuardRejected unless the
    SQL is a read the guard accepts, and IngestionIncomplete before the schema is read.
    """
    found, _ = _connection(engine, principal, connection_id)
    store = PostgresStateStore(engine, principal.tenant_id)
    source: Source = "seed"
    if new.question is not None and new.sql is not None:
        question, sql = new.question, new.sql
    else:
        question, sql, source = _promoted(store, found, new.trace_id or "")
    tables = _guarded_read(engine, principal, store, found, sql)
    query = VerifiedQuery(
        id=new_id(),
        question=question,
        sql=sql,
        tables=tables,
        source=source,
        last_confirmed_at=_now(),
    )
    store.save_verified_query(found, query)
    details = {"query_id": query.id, "source": source, "trace_id": new.trace_id}
    _audit(engine, principal, "verified_query.saved", found, details)
    return _query_out(query)


def remove_query(engine: Engine, principal: Principal, connection_id: str, query_id: str) -> None:
    """Raises NotFound."""
    found, _ = _connection(engine, principal, connection_id)
    if not PostgresStateStore(engine, principal.tenant_id).remove_verified_query(found, query_id):
        raise NotFound(f"there is no verified query {query_id}")
    _audit(engine, principal, "verified_query.removed", found, {"query_id": query_id})


def give_feedback(engine: Engine, principal: Principal, given: FeedbackIn) -> FeedbackOut:
    """Mark the caller's own answer right or wrong; giving it again replaces it.

    Raises NotFound for a trace that doesn't exist or that another member asked.
    """
    store = PostgresStateStore(engine, principal.tenant_id)
    trace = store.trace(given.trace_id)
    if trace is None or trace.caller != principal.user_id:
        raise NotFound(f"there is no answer {given.trace_id} of yours")
    store.save_trace(trace.model_copy(update={"feedback": given.correct}))
    return FeedbackOut(trace_id=trace.id, correct=given.correct)


def _connection(engine: Engine, principal: Principal, connection_id: str) -> tuple[str, str]:
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        found = get_connection(connection, connection_id).id
        return found, stored_info(connection, found).dialect


def _checked(term: GlossaryTerm, dialect: str) -> GlossaryTerm:
    """A hint that doesn't parse would be left out for every analyst, so refuse it now."""
    if term.sql_hint and dialect == "mongodb":
        _check_mongodb_hint(term.sql_hint)
    elif term.sql_hint:
        try:
            sqlglot.parse_one(term.sql_hint, read="mysql" if dialect == "mysql" else "postgres")
        except sqlglot.errors.SqlglotError as error:
            raise InvalidRequest(
                "the SQL hint doesn't parse", hint="Give a condition such as active = 1."
            ) from error
    synonyms = tuple(dict.fromkeys(name.strip() for name in term.synonyms if name.strip()))
    return term.model_copy(update={"term": term.term.strip(), "synonyms": synonyms})


def _check_mongodb_hint(hint: str) -> None:
    """The collection comes first, because it decides which analysts see the term."""
    collection, separator, condition = hint.partition(": ")
    try:
        readable = isinstance(json.loads(condition), dict)
    except ValueError:
        readable = False
    if not (separator and re.fullmatch(r"[\w.-]+", collection.strip()) and readable):
        raise InvalidRequest(
            "the hint must be a collection and a condition in JSON",
            hint='Write it like orders: {"status": "paid"}.',
        )


def _find_term(terms: list[GlossaryTerm], name: str) -> GlossaryTerm | None:
    wanted = name.strip().casefold()
    return next((term for term in terms if term.term.casefold() == wanted), None)


def _promoted(
    store: PostgresStateStore, connection_id: str, trace_id: str
) -> tuple[str, str, Source]:
    trace: Trace | None = store.trace(trace_id)
    sql = answer_sql(trace) if trace is not None else None
    if trace is None or trace.connection_id != connection_id:
        raise NotFound(f"there is no answer {trace_id} on this connection")
    if trace.feedback is not True or sql is None:
        raise NotFound(
            f"answer {trace_id} isn't marked right",
            hint="The person who asked marks it right first.",
        )
    return trace.standalone_question or trace.question, sql, "user_feedback"


def _guarded_read(
    engine: Engine, principal: Principal, store: PostgresStateStore, connection_id: str, sql: str
) -> tuple[TableRef, ...]:
    decision = check(sql, _read_context(engine, principal, store, connection_id))
    if decision.guarded is None or decision.guarded.kind != "read":
        reasons = "; ".join(decision.reasons) or "it is not a read"
        raise GuardRejected(f"a verified query must be a read the guard accepts: {reasons}")
    return tuple(sorted(decision.guarded.tables, key=str))


def _read_context(
    engine: Engine, principal: Principal, store: PostgresStateStore, connection_id: str
) -> GuardContext:
    """Today's schema for reads, every table. Raises IngestionIncomplete."""
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        info = stored_info(connection, connection_id)
    version = ready_version(store, connection_id)
    catalog = Catalog(store.tables(version), store.relationships(version))
    return catalog.guard_context(info.default_schema, ExecutionConfig().row_cap, info.dialect)


def _refs(names: frozenset[str]) -> frozenset[TableRef]:
    return frozenset(
        TableRef(schema=schema, name=name)
        for schema, _, name in (item.partition(".") for item in names)
        if name
    )


def _audit(
    engine: Engine, principal: Principal, action: str, subject: str, details: dict[str, Any]
) -> None:
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        record_audit(connection, principal, action, subject, details)


def _now() -> datetime:
    return datetime.now(UTC)


def _term_out(term: GlossaryTerm) -> TermOut:
    return TermOut(
        term=term.term,
        synonyms=list(term.synonyms),
        definition=term.definition,
        sql_hint=term.sql_hint,
        last_confirmed_at=term.last_confirmed_at,
    )


def _query_out(query: VerifiedQuery) -> QueryOut:
    return QueryOut(
        id=query.id,
        question=query.question,
        sql=query.sql,
        tables=[str(table) for table in query.tables],
        source=query.source,
        last_confirmed_at=query.last_confirmed_at,
    )
