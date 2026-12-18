"""Answer a question from start to finish, reads only (LLD 9.1).

Result rows go to the caller and to the result checks. They never go into a prompt.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

import psycopg
import pymysql

from dbsay.adapters.sql.common import ReadLimits, ReadResult, run_read
from dbsay.guard import GuardContext
from dbsay.guard.fanout import KeyFacts
from dbsay.llm import LLMClient, QuestionBudget
from dbsay.models import (
    ColumnProfile,
    Dialect,
    DistinctValues,
    RawTable,
    Relationship,
    TableRecord,
    TableRef,
    Turn,
)
from dbsay.pipeline.generate import Draft, Knowledge, Question, Refusal, generate
from dbsay.pipeline.result_checks import check_result
from dbsay.pipeline.understand import Calendar, Verdict, check_completeness, rewrite
from dbsay.retrieval.hybrid import RetrievedTables, Retriever
from dbsay.retrieval.knowledge import FoundKnowledge, KnowledgeBase
from dbsay.tools import TableDetails, build_toolbox
from dbsay.types import ResultWarning

Connection = psycopg.Connection | pymysql.Connection


@dataclass(frozen=True)
class Answer:
    question: str
    standalone_question: str
    draft: Draft
    result: ReadResult
    assumptions: tuple[str, ...]
    warnings: tuple[ResultWarning, ...]


@dataclass(frozen=True)
class Clarification:
    """`sql` is set when the query ran, but its result looked wrong."""

    standalone_question: str
    clarifying_question: str
    options: tuple[str, ...]
    reason: Literal["incomplete", "ambiguous_term", "logical_warning"]
    sql: str | None = None


@dataclass(frozen=True)
class Prepared:
    """What is known before any SQL is written. `verdict` is None if the check is off."""

    standalone_question: str
    tables: RetrievedTables
    knowledge: FoundKnowledge
    verdict: Verdict | None


class Catalog:
    """Everything known about the tables of one database."""

    def __init__(
        self,
        raw_tables: Iterable[RawTable],
        records: Iterable[TableRecord],
        links: Iterable[Relationship],
    ) -> None:
        self.raw = {table.ref: table for table in raw_tables}
        self.records = {table.ref: table for table in records}
        self._inferred: dict[TableRef, list[Relationship]] = defaultdict(list)
        for link in links:
            if link.kind == "inferred":
                self._inferred[link.source].append(link)

    def table_details(self, table: TableRef) -> TableDetails | None:
        raw = self.raw.get(table)
        if raw is None:
            return None
        record = self.records.get(table)
        return TableDetails(
            table=raw,
            description=record.description if record else None,
            profiles=_profiles(record) if record else {},
            inferred=tuple(self._inferred[table]),
        )

    @property
    def distinct(self) -> dict[TableRef, dict[str, DistinctValues]]:
        return {
            ref: {
                name: profile.distinct
                for name, profile in _profiles(record).items()
                if profile.distinct is not None
            }
            for ref, record in self.records.items()
        }

    def guard_context(
        self, default_schema: str, row_cap: int, dialect: Dialect = "postgres"
    ) -> GuardContext:
        return GuardContext(
            tables={
                ref: {column.name: column.data_type for column in table.columns}
                for ref, table in self.raw.items()
            },
            default_schema=default_schema,
            row_cap=row_cap,
            dialect=dialect,
            key_facts=KeyFacts.from_tables(self.raw.values(), distinct=self.distinct),
        )


def _profiles(record: TableRecord) -> dict[str, ColumnProfile]:
    return {
        column.name: ColumnProfile(
            pii=column.pii,
            distinct=DistinctValues(values=column.distinct_values, complete=column.values_complete)
            if column.distinct_values is not None
            else None,
        )
        for column in record.columns
    }


@dataclass(frozen=True)
class PipelineConfig:
    model: str | None = None  # None means the client's default
    small_model: str | None = None  # for the rewrite and the completeness check
    tools: bool = True
    completeness: bool = True
    dialect: Dialect = "postgres"
    default_schema: str = "public"  # on MySQL the database
    limits: ReadLimits = field(default_factory=ReadLimits)


class Pipeline:
    """One database. Needs a connection with the read credential for each question."""

    def __init__(
        self,
        client: LLMClient,
        catalog: Catalog,
        retriever: Retriever,
        knowledge: KnowledgeBase,
        connect: Callable[[], Connection],
        config: PipelineConfig | None = None,
    ) -> None:
        self._client = client
        self._catalog = catalog
        self._retriever = retriever
        self._knowledge = knowledge
        self._connect = connect
        self._config = config or PipelineConfig()
        self._context = catalog.guard_context(
            self._config.default_schema, self._config.limits.row_cap, self._config.dialect
        )
        self._distinct = catalog.distinct

    def ask(
        self,
        question: str,
        calendar: Calendar,
        *,
        history: Sequence[Turn] = (),
        allowed_tables: frozenset[TableRef] | None = None,
        budget: QuestionBudget | None = None,
    ) -> Answer | Clarification | Refusal:
        """Raises BudgetExceeded, GenerationFailed, LLMUnavailable, QueryFailed, QueryTimeout."""
        config = self._config
        budget = budget or QuestionBudget()
        context = replace(self._context, allowed_tables=allowed_tables)
        prepared = self.prepare(
            question, calendar, history=history, allowed_tables=allowed_tables, budget=budget
        )
        standalone, verdict = prepared.standalone_question, prepared.verdict
        if verdict is not None and verdict.asks:
            return Clarification(
                standalone, verdict.clarifying_question, tuple(verdict.options), verdict.reason
            )
        assumptions = tuple(verdict.assumptions) if verdict else ()

        draft = self._generate(prepared, calendar, assumptions, context, budget)
        if isinstance(draft, Refusal):
            return draft
        connection = self._connect()
        try:
            result = run_read(connection, draft.guarded, config.limits)
        finally:
            connection.close()
        warnings = self._check(draft, result, context)
        blocking = next((warning for warning in warnings if warning.blocking), None)
        if blocking is not None:
            return Clarification(
                standalone, blocking.message, blocking.options, "logical_warning", draft.sql
            )
        return Answer(
            question=question,
            standalone_question=standalone,
            draft=draft,
            result=result,
            assumptions=tuple(dict.fromkeys((*assumptions, *draft.assumptions))),
            warnings=tuple(warnings),
        )

    def prepare(
        self,
        question: str,
        calendar: Calendar,
        *,
        history: Sequence[Turn] = (),
        allowed_tables: frozenset[TableRef] | None = None,
        budget: QuestionBudget | None = None,
    ) -> Prepared:
        """Everything that comes before writing SQL."""
        config = self._config
        budget = budget or QuestionBudget()
        context = replace(self._context, allowed_tables=allowed_tables)
        standalone = rewrite(self._client, question, history, budget, config.small_model)
        found = self._knowledge.find(standalone, context)
        tables = self._retriever.retrieve(standalone, allowed_tables, found.needed_tables)
        verdict = None
        if config.completeness:
            verdict = check_completeness(
                self._client,
                standalone,
                tables.tables,
                found.glossary,
                calendar,
                budget,
                config.small_model,
            )
        return Prepared(standalone, tables, found, verdict)

    def _generate(
        self,
        prepared: Prepared,
        calendar: Calendar,
        assumptions: tuple[str, ...],
        context: GuardContext,
        budget: QuestionBudget,
    ) -> Draft | Refusal:
        details = (self._catalog.table_details(table.ref) for table in prepared.tables.tables)
        found = prepared.knowledge
        toolbox = None
        if self._config.tools:
            toolbox = build_toolbox(context, self._catalog, self._knowledge.terms_for(context))
        return generate(
            self._client,
            Question(
                text=prepared.standalone_question, assumptions=assumptions, **calendar.model_dump()
            ),
            Knowledge(
                tables=tuple(item for item in details if item is not None),
                glossary=found.glossary,
                examples=found.examples,
                patterns=found.patterns,
            ),
            context,
            budget,
            toolbox=toolbox,
            model=self._config.model,
        )

    def _check(
        self, draft: Draft, result: ReadResult, context: GuardContext
    ) -> list[ResultWarning]:
        return check_result(
            draft.guarded,
            result,
            row_estimates={ref: table.row_estimate for ref, table in self._catalog.raw.items()},
            distinct=self._distinct,
            dialect=context.dialect,
        )
