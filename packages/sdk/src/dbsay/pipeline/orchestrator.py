"""Answer a question from start to finish, reads only (LLD 9.1).

Result rows go to the caller and to the result checks. They never go into a prompt.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel

from dbsay.adapters.base import DatabaseAdapter, ReadLimits, ReadResult
from dbsay.dashboards.models import DashboardEdit, DashboardPlan, Form, FormAnswer
from dbsay.dashboards.planner import (
    CurrentChart,
    Known,
    ask_form,
    describe,
    edit_charts,
    plan_charts,
)
from dbsay.errors import ConfigError, QueryFailed, WritesDisabled
from dbsay.guard import GuardContext
from dbsay.guard.fanout import KeyFacts
from dbsay.ids import new_id
from dbsay.llm import LLMClient, LLMResponse, Message, QuestionBudget, ToolSpec
from dbsay.llm.base import prompts_used
from dbsay.models import (
    ColumnProfile,
    Dialect,
    DistinctValues,
    GlossaryTerm,
    Relationship,
    TableRecord,
    TableRef,
    Turn,
)
from dbsay.observability.logging import log_fields
from dbsay.observability.trace import Span, Trace, TraceRecorder
from dbsay.pipeline.conversation import Conversation
from dbsay.pipeline.generate import Draft, Knowledge, Question, Refusal, generate
from dbsay.pipeline.result_checks import check_result
from dbsay.pipeline.structure import SchemaAnswer, answer_structure, may_be_about_structure
from dbsay.pipeline.understand import Calendar, Verdict, check_completeness, rewrite
from dbsay.retrieval.context import schema_context
from dbsay.retrieval.hybrid import RetrievedTables, Retriever
from dbsay.retrieval.knowledge import FoundKnowledge, KnowledgeBase
from dbsay.store.base import StateStore
from dbsay.tools import TableDetails, build_toolbox
from dbsay.types import ResultWarning
from dbsay.writes.flow import WriteFlow
from dbsay.writes.models import WriteRequest

Planned = Form | DashboardPlan | DashboardEdit


@dataclass(frozen=True)
class Answer:
    question: str
    standalone_question: str
    draft: Draft
    result: ReadResult
    assumptions: tuple[str, ...]
    warnings: tuple[ResultWarning, ...]
    trace_id: str | None = None
    glossary_terms: tuple[str, ...] = ()


@dataclass(frozen=True)
class Clarification:
    """`sql` is set when the query ran, but its result looked wrong."""

    standalone_question: str
    clarifying_question: str
    options: tuple[str, ...]
    reason: Literal["incomplete", "ambiguous_term", "logical_warning"]
    sql: str | None = None
    trace_id: str | None = None


@dataclass(frozen=True)
class WriteProposal:
    """A change waiting for approval. Nothing has run; `request.preview` shows what would."""

    standalone_question: str
    draft: Draft
    request: WriteRequest
    trace_id: str | None = None


@dataclass(frozen=True)
class Prepared:
    """What is known before any SQL is written. `verdict` is None if the check is off.

    `about` is set when the question was about the database itself. Then there is no verdict,
    and no SQL to write.
    """

    standalone_question: str
    tables: RetrievedTables
    knowledge: FoundKnowledge
    verdict: Verdict | None
    about: SchemaAnswer | None = None


class Catalog:
    """Everything known about the tables of one database."""

    def __init__(self, records: Iterable[TableRecord], links: Iterable[Relationship]) -> None:
        self.records = {table.ref: table for table in records}
        self.raw = {ref: record.raw for ref, record in self.records.items()}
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
        self,
        default_schema: str,
        row_cap: int,
        dialect: Dialect = "postgres",
        mode: Literal["read_only", "read_write"] = "read_only",
    ) -> GuardContext:
        return GuardContext(
            tables={
                ref: {column.name: column.data_type for column in table.columns}
                for ref, table in self.raw.items()
            },
            mode=mode,
            primary_keys={ref: table.primary_key for ref, table in self.raw.items()},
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
class Refreshed:
    """The schema after a refresh. The retriever reads the new version."""

    catalog: Catalog
    retriever: Retriever


class SchemaRefresher(Protocol):
    def refresh(self, tables: frozenset[TableRef]) -> Refreshed:
        """Re-read these tables from the database, store them, and return the new schema.

        A table that no longer exists is left out of the new catalog.
        """
        ...


Outcome = Answer | SchemaAnswer | Clarification | Refusal | WriteProposal


class _RecordingClient:
    """Passes calls through and notes each reply's model and prompts in the open span."""

    def __init__(self, client: LLMClient, recorder: TraceRecorder) -> None:
        self._client = client
        self._recorder = recorder

    @property
    def identity(self) -> dict[str, Any]:
        return self._client.identity

    def complete(
        self,
        messages: list[Message],
        *,
        budget: QuestionBudget,
        tools: list[ToolSpec] | None = None,
        response_schema: type[BaseModel] | None = None,
        model: str | None = None,
    ) -> LLMResponse:
        response = self._client.complete(
            messages, budget=budget, tools=tools, response_schema=response_schema, model=model
        )
        self._recorder.record_call(response.model, response.prompts or prompts_used(messages))
        return response


@dataclass(frozen=True)
class PipelineConfig:
    model: str | None = None  # None means the client's default
    small_model: str | None = None  # for the rewrite and the completeness check
    tools: bool = True
    completeness: bool = True
    dialect: Dialect = "postgres"
    default_schema: str = "public"  # on MySQL the database
    limits: ReadLimits = field(default_factory=ReadLimits)
    max_context_tokens: int = 8_000
    connection_id: str = "default"


class Pipeline:
    """Answers questions about one database."""

    def __init__(
        self,
        client: LLMClient,
        catalog: Catalog,
        retriever: Retriever,
        knowledge: KnowledgeBase,
        database: DatabaseAdapter,
        config: PipelineConfig | None = None,
        *,
        store: StateStore | None = None,
        refresher: SchemaRefresher | None = None,
        writes: WriteFlow | None = None,
    ) -> None:
        """Without `store` there are no traces and no stored conversations. Without `refresher`
        a query on a table or column that is gone raises QueryFailed. Without `writes` the model
        is never offered a change, and the guard refuses one."""
        self._client = client
        self._retriever = retriever
        self._knowledge = knowledge
        self._database = database
        self._config = config or PipelineConfig()
        self._store = store
        self._refresher = refresher
        self._writes = writes
        self._use(catalog)

    @property
    def guard_context(self) -> GuardContext:
        """The guard context of the current schema, for every table."""
        return self._context

    def _use(self, catalog: Catalog) -> None:
        self._catalog = catalog
        self._context = catalog.guard_context(
            self._config.default_schema,
            self._config.limits.row_cap,
            self._config.dialect,
            mode="read_write" if self._writes is not None else "read_only",
        )
        self._distinct = catalog.distinct

    def ask(
        self,
        question: str,
        calendar: Calendar,
        *,
        history: Sequence[Turn] = (),
        conversation_id: str | None = None,
        caller: str = "library",
        allowed_tables: frozenset[TableRef] | None = None,
        budget: QuestionBudget | None = None,
        on_step: Callable[[Span], None] | None = None,
        trace_id: str | None = None,
    ) -> Outcome:
        """Answer one question. With a store, the trace is saved, also when this raises.

        `on_step` sees each stage's span as it finishes (see TraceRecorder). `trace_id` lets the
        caller name the trace before it starts, to show it while the question runs.

        With `conversation_id` the history comes from the store, and an answer is added to it.
        Raises BudgetExceeded, GenerationFailed, LLMUnavailable, QueryFailed, QueryTimeout.
        """
        conversation = self._conversation(conversation_id, history)
        if conversation is not None:
            history = conversation.history()
        budget = budget or QuestionBudget()
        recorder = TraceRecorder(budget, on_span=on_step)
        trace = Trace(
            id=trace_id or new_id(),
            connection_id=self._config.connection_id,
            created_at=datetime.now(UTC),
            caller=caller,
            question=question,
        )
        try:
            with log_fields(trace_id=trace.id, connection_id=self._config.connection_id):
                outcome = self._answer(
                    question, calendar, history, allowed_tables, budget, recorder, caller
                )
        except Exception as error:
            self._save_trace(trace, recorder, getattr(error, "code", "internal_error"))
            raise
        if conversation is not None and isinstance(outcome, Answer):
            conversation.append(outcome.standalone_question, outcome.draft.sql)
        if conversation is not None and isinstance(outcome, SchemaAnswer):
            conversation.append(outcome.standalone_question, "")
        if not self._save_trace(trace, recorder, _kind(outcome)):
            return outcome
        return replace(outcome, trace_id=trace.id)

    def plan_dashboard(
        self,
        request: str,
        calendar: Calendar,
        *,
        answers: Sequence[FormAnswer] = (),
        skip_questions: bool = False,
        caller: str = "library",
        allowed_tables: frozenset[TableRef] | None = None,
        budget: QuestionBudget | None = None,
        trace_id: str | None = None,
    ) -> Form | DashboardPlan:
        """Return the questions to ask first, or the planned charts (LLD 15.3).

        With `answers` or `skip_questions` it is always a plan. Runs no query. Raises
        BudgetExceeded, ConfigError on MongoDB, GenerationFailed, LLMUnavailable.
        """

        def work(client: LLMClient, recorder: TraceRecorder, used: QuestionBudget) -> Planned:
            texts = [request, describe(request, answers)] if answers else [request]
            known = self._known_for(texts, allowed_tables, recorder)
            if not answers and not skip_questions:
                with recorder.span("dashboard_form") as outputs:
                    form = ask_form(
                        client, request, known, calendar, used, self._config.small_model
                    )
                    outputs["questions"] = len(form.questions) if form else 0
                if form is not None:
                    return form
            with recorder.span("dashboard_plan") as outputs:
                plan = plan_charts(
                    client, request, answers, known, calendar, used, self._config.model
                )
                outputs["charts"] = [chart.sql for chart in plan.charts]
                outputs["left_out"] = [item.title for item in plan.left_out]
            return plan

        planned = self._planned(work, request, caller, budget, trace_id)
        assert not isinstance(planned, DashboardEdit)  # noqa: S101 - narrows the type
        return planned

    def edit_dashboard(
        self,
        request: str,
        current: Sequence[CurrentChart],
        calendar: Calendar,
        *,
        caller: str = "library",
        allowed_tables: frozenset[TableRef] | None = None,
        budget: QuestionBudget | None = None,
        trace_id: str | None = None,
    ) -> DashboardEdit:
        """Return the changes the request asks for. Raises what plan_dashboard() raises."""

        def work(client: LLMClient, recorder: TraceRecorder, used: QuestionBudget) -> Planned:
            titles = "\n".join(item.chart.title for item in current)
            known = self._known_for([request, titles], allowed_tables, recorder)
            with recorder.span("dashboard_edit", charts=len(current)) as outputs:
                edit = edit_charts(
                    client, request, current, known, calendar, used, self._config.model
                )
                outputs["edits"] = [item.action for item in edit.edits]
                outputs["charts"] = [item.chart.sql for item in edit.edits if item.chart]
            return edit

        edited = self._planned(work, request, caller, budget, trace_id)
        assert isinstance(edited, DashboardEdit)  # noqa: S101 - narrows the type
        return edited

    def _planned(
        self,
        work: Callable[[LLMClient, TraceRecorder, QuestionBudget], Planned],
        request: str,
        caller: str,
        budget: QuestionBudget | None,
        trace_id: str | None,
    ) -> Planned:
        """Run a planning step with a trace, which is saved also when it raises."""
        if self._config.dialect == "mongodb":
            # Filters are written into a chart's SQL (ADR 0010), and a pipeline has none.
            raise ConfigError("dashboards don't work on MongoDB yet")
        used = budget or QuestionBudget()
        recorder = TraceRecorder(used)
        trace = Trace(
            id=trace_id or new_id(),
            connection_id=self._config.connection_id,
            created_at=datetime.now(UTC),
            caller=caller,
            question=request,
        )
        try:
            with log_fields(trace_id=trace.id, connection_id=self._config.connection_id):
                planned = work(_RecordingClient(self._client, recorder), recorder, used)
        except Exception as error:
            self._save_trace(trace, recorder, getattr(error, "code", "internal_error"))
            raise
        outcome = {Form: "dashboard_form", DashboardPlan: "dashboard_plan"}.get(
            type(planned), "dashboard_edit"
        )
        if not self._save_trace(trace, recorder, outcome):
            return planned
        return planned.model_copy(update={"trace_id": trace.id})

    def _known_for(
        self,
        texts: Sequence[str],
        allowed_tables: frozenset[TableRef] | None,
        recorder: TraceRecorder,
    ) -> Known:
        """Search once for each text and keep what any of them found, the first text's tables
        first. Searching for all of it at once let the answers of a form crowd out the tables
        the request itself is about."""
        context = replace(self._context, allowed_tables=allowed_tables, mode="read_only")
        with recorder.span("retrieve") as outputs:
            tables: dict[TableRef, None] = {}
            glossary: dict[str, GlossaryTerm] = {}
            for text in filter(None, texts):
                found = self._knowledge.find(text, context)
                near = self._retriever.retrieve(text, allowed_tables, found.needed_tables)
                tables.update(dict.fromkeys(table.ref for table in near.tables))
                glossary.update({term.term: term for term in found.glossary})
            outputs["tables"] = [str(table) for table in tables]
            outputs["glossary"] = list(glossary)
        details = [self._catalog.table_details(table) for table in tables]
        rest = [
            self._catalog.table_details(table)
            for table in sorted(filter(context.permits, context.tables), key=str)
            if table not in tables
        ]
        # A dashboard needs more than one question does. If the whole schema fits, show it all.
        everything = [item for item in (*details, *rest) if item is not None]
        if schema_context(everything, context, self._config.max_context_tokens)[1] == []:
            details = [*details, *rest]
        return Known(
            tables=tuple(item for item in details if item is not None),
            glossary=tuple(glossary.values()),
            context=context,
            max_context_tokens=self._config.max_context_tokens,
        )

    def _conversation(
        self, conversation_id: str | None, history: Sequence[Turn]
    ) -> Conversation | None:
        if conversation_id is None:
            return None
        if self._store is None:
            raise ConfigError("conversation_id needs a state store; pass store= to the pipeline")
        if history:
            raise ConfigError("pass history or conversation_id, not both")
        return Conversation(self._store, self._config.connection_id, conversation_id)

    def _save_trace(self, trace: Trace, recorder: TraceRecorder, outcome: str) -> bool:
        if self._store is None:
            return False
        standalone = recorder.output("rewrite", "standalone_question")
        if not isinstance(standalone, str):
            standalone = None
        self._store.save_trace(
            trace.model_copy(
                update={
                    "standalone_question": standalone,
                    "outcome": outcome,
                    "spans": recorder.spans,
                }
            )
        )
        return True

    def _answer(
        self,
        question: str,
        calendar: Calendar,
        history: Sequence[Turn],
        allowed_tables: frozenset[TableRef] | None,
        budget: QuestionBudget,
        recorder: TraceRecorder,
        caller: str,
    ) -> Outcome:
        prepared = self.prepare(
            question,
            calendar,
            history=history,
            allowed_tables=allowed_tables,
            budget=budget,
            recorder=recorder,
        )
        if prepared.about is not None:
            return prepared.about
        standalone, verdict = prepared.standalone_question, prepared.verdict
        if verdict is not None and verdict.asks:
            return Clarification(
                standalone, verdict.clarifying_question, tuple(verdict.options), verdict.reason
            )
        assumptions = tuple(verdict.assumptions) if verdict else ()
        run = self._generate_and_run(
            prepared, calendar, assumptions, allowed_tables, budget, recorder
        )
        if isinstance(run, Refusal):
            return run
        context = replace(self._context, allowed_tables=allowed_tables)
        if isinstance(run, Draft):
            return self._propose(run, standalone, context, caller, recorder)
        draft, result = run
        with recorder.span("result_checks") as outputs:
            warnings = self._check(draft, result, context)
            outputs["warnings"] = [warning.check for warning in warnings]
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
            glossary_terms=tuple(term.term for term in prepared.knowledge.glossary),
        )

    def _generate_and_run(
        self,
        prepared: Prepared,
        calendar: Calendar,
        assumptions: tuple[str, ...],
        allowed_tables: frozenset[TableRef] | None,
        budget: QuestionBudget,
        recorder: TraceRecorder,
    ) -> tuple[Draft, ReadResult] | Draft | Refusal:
        """Generate and run the query. A write comes back as a draft and is not run.

        A table or column that is gone means the stored schema is out of date: refresh the
        tables the query used and generate once more (LLD 9.7).
        """
        for attempt in (1, 2):
            context = replace(self._context, allowed_tables=allowed_tables)
            with recorder.span("generate", attempt=attempt) as outputs:
                draft = self._generate(prepared, calendar, assumptions, context, budget, recorder)
                outputs["outcome"] = _kind(draft)
                if isinstance(draft, Draft):
                    outputs["sql"] = draft.sql
                    outputs["explanation"] = draft.explanation
                    outputs["tables_used"] = [str(table) for table in draft.tables_used]
            if isinstance(draft, Refusal) or draft.guarded.kind == "write":
                return draft
            try:
                return draft, self._execute(draft, recorder)
            except QueryFailed as error:
                refresher = self._refresher
                if attempt == 2 or not error.missing_object or refresher is None:
                    raise
                self._refresh(refresher, draft.guarded.tables, recorder)
        raise AssertionError("unreachable: the second attempt returns or raises")

    def _propose(
        self,
        draft: Draft,
        standalone: str,
        context: GuardContext,
        caller: str,
        recorder: TraceRecorder,
    ) -> WriteProposal:
        flow = self._write_flow()
        with recorder.span("propose") as outputs:
            request = flow.propose(draft.guarded, context, requested_by=caller)
            outputs["write_request_id"] = request.id
            outputs["affected_rows"] = request.preview.affected_rows
        return WriteProposal(standalone, draft, request)

    def approve_write(self, request_id: str, approved_by: str, sql_hash: str) -> WriteRequest:
        """Approve the statement whose hash the approver was shown. See WriteFlow.approve."""
        return self._write_flow().approve(request_id, approved_by, sql_hash)

    def reject_write(self, request_id: str, rejected_by: str) -> WriteRequest:
        return self._write_flow().reject(request_id, rejected_by)

    def execute_write(
        self,
        request_id: str,
        executed_by: str,
        allowed_tables: frozenset[TableRef] | None = None,
    ) -> WriteRequest:
        """Run an approved write once, checked against today's schema and permissions.

        See WriteFlow.execute for what it raises.
        """
        context = replace(self._context, allowed_tables=allowed_tables)
        return self._write_flow().execute(request_id, context, executed_by)

    def _write_flow(self) -> WriteFlow:
        if self._writes is None:
            raise WritesDisabled(
                "writes are turned off for this pipeline",
                hint="Give the connection a write DSN with its own database role.",
            )
        return self._writes

    def _execute(self, draft: Draft, recorder: TraceRecorder) -> ReadResult:
        with recorder.span("execute") as outputs:
            result = self._database.run_read(draft.guarded, self._config.limits)
            outputs["rows"] = len(result.rows)
            outputs["truncated"] = result.truncated
        return result

    def _refresh(
        self, refresher: SchemaRefresher, tables: frozenset[TableRef], recorder: TraceRecorder
    ) -> None:
        with recorder.span("refresh", tables=sorted(map(str, tables))):
            refreshed = refresher.refresh(tables)
        self._retriever = refreshed.retriever
        self._use(refreshed.catalog)

    def prepare(
        self,
        question: str,
        calendar: Calendar,
        *,
        history: Sequence[Turn] = (),
        allowed_tables: frozenset[TableRef] | None = None,
        budget: QuestionBudget | None = None,
        recorder: TraceRecorder | None = None,
    ) -> Prepared:
        """Everything that comes before writing SQL."""
        config = self._config
        budget = budget or QuestionBudget()
        recorder = recorder or TraceRecorder(budget)
        client = _RecordingClient(self._client, recorder)
        context = replace(self._context, allowed_tables=allowed_tables)
        with recorder.span("rewrite", history_turns=len(history)) as outputs:
            standalone = rewrite(client, question, history, budget, config.small_model)
            outputs["standalone_question"] = standalone
        with recorder.span("retrieve") as outputs:
            found = self._knowledge.find(standalone, context)
            tables = self._retriever.retrieve(standalone, allowed_tables, found.needed_tables)
            outputs["seeds"] = [str(table.ref) for table in tables.seeds]
            outputs["bridges"] = [str(table.ref) for table in tables.bridges]
            outputs["glossary"] = [term.term for term in found.glossary]
            outputs["examples"] = len(found.examples)
            outputs["patterns"] = [pattern.name for pattern in found.patterns]
        if may_be_about_structure(standalone):
            with recorder.span("structure") as outputs:
                about = answer_structure(
                    client,
                    standalone,
                    self._by_relevance([table.ref for table in tables.tables]),
                    context,
                    budget,
                    config.max_context_tokens,
                    config.small_model,
                )
                outputs["about_structure"] = about is not None
                outputs["tables"] = [str(table) for table in about.tables] if about else []
            if about is not None:
                return Prepared(standalone, tables, found, None, about)
        verdict = None
        if config.completeness:
            with recorder.span("completeness") as outputs:
                verdict = check_completeness(
                    client,
                    standalone,
                    tables.tables,
                    found.glossary,
                    calendar,
                    budget,
                    config.small_model,
                    config.dialect,
                )
                outputs["asks"] = verdict.asks
                outputs["assumptions"] = list(verdict.assumptions)
        return Prepared(standalone, tables, found, verdict)

    def _by_relevance(self, found: Sequence[TableRef]) -> list[TableDetails]:
        """Every table: those search found first, then the largest."""

        def rows(table: TableRef) -> tuple[int, str]:
            return -(self._catalog.raw[table].row_estimate or 0), str(table)

        order = dict.fromkeys((*found, *sorted(self._catalog.raw, key=rows)))
        details = (self._catalog.table_details(table) for table in order)
        return [item for item in details if item is not None]

    def _generate(
        self,
        prepared: Prepared,
        calendar: Calendar,
        assumptions: tuple[str, ...],
        context: GuardContext,
        budget: QuestionBudget,
        recorder: TraceRecorder,
    ) -> Draft | Refusal:
        details = (self._catalog.table_details(table.ref) for table in prepared.tables.tables)
        found = prepared.knowledge
        toolbox = None
        if self._config.tools:
            toolbox = build_toolbox(context, self._catalog, self._knowledge.terms_for(context))
        return generate(
            _RecordingClient(self._client, recorder),
            Question(
                text=prepared.standalone_question, assumptions=assumptions, **calendar.model_dump()
            ),
            Knowledge(
                tables=tuple(item for item in details if item is not None),
                glossary=found.glossary,
                examples=found.examples,
                patterns=found.patterns,
                max_context_tokens=self._config.max_context_tokens,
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


def _kind(outcome: Outcome | Draft) -> str:
    kinds: dict[type, str] = {
        Answer: "answer",
        SchemaAnswer: "schema_answer",
        Clarification: "clarification",
        Refusal: "refusal",
        WriteProposal: "write_proposal",
    }
    return kinds.get(type(outcome), "draft")
