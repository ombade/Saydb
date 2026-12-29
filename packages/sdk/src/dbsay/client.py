"""DbSay: the public entry point of the SDK (LLD 3, 9.1).

from dbsay import DbSay

with DbSay.connect() as db:      # settings from DBSAY_* variables or dbsay.toml
    db.ingest()
    answer = db.ask("How many films are in each category?")
"""

from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime
from pathlib import Path
from threading import Lock
from types import TracebackType
from typing import Any, Self
from zoneinfo import ZoneInfo

from dbsay.adapters.base import ConnectionInfo, DatabaseAdapter, ReadLimits
from dbsay.adapters.registry import connection_id, open_adapter
from dbsay.config import DbSayConfig
from dbsay.dashboards.models import DashboardEdit, DashboardPlan, Form, FormAnswer
from dbsay.dashboards.planner import CurrentChart
from dbsay.embeddings.base import Embedder
from dbsay.errors import InsecureCredentials
from dbsay.ingestion.pipeline import Estimate, IngestionOptions, Progress, ingest, ready_version
from dbsay.jobs.base import JobControl, JobStatus
from dbsay.jobs.inprocess import InProcessJobRunner
from dbsay.llm import CachedLLMClient, LLMClient, OpenAICompatClient, QuestionBudget
from dbsay.models import GlossaryTerm, TableRef, VerifiedQuery
from dbsay.observability.trace import Span, Trace
from dbsay.pipeline import orchestrator as internal
from dbsay.pipeline.generate import Refusal as InternalRefusal
from dbsay.pipeline.structure import SchemaAnswer as InternalSchemaAnswer
from dbsay.pipeline.understand import Calendar
from dbsay.retrieval.hybrid import Retriever
from dbsay.retrieval.knowledge import Curator, KnowledgeBase
from dbsay.store.base import StateStore
from dbsay.store.sqlite import SqliteStateStore
from dbsay.tools import load_patterns
from dbsay.types import Answer, Clarification, Refusal, SchemaAnswer, WriteProposal
from dbsay.writes.flow import WriteFlow
from dbsay.writes.models import WriteLimits, WriteRequest

Result = Answer | SchemaAnswer | Clarification | Refusal | WriteProposal
INGEST = "ingest"
PLANNING_DEADLINE_S = 90.0


class DbSay:
    """Ask one database questions in plain English.

    Build it with `connect()`. Read the schema once with `ingest()`, then `ask()`. A change the
    user asks for comes back as a WriteProposal, and runs only after `approve()` and
    `execute_write()`, and only if the configuration has a write connection string.

    The constructor takes every part, so tests and notebooks can swap any of them.
    `connection_name` is the id the state store keeps this database under; by default it is
    derived from the read connection string.
    """

    def __init__(
        self,
        config: DbSayConfig,
        adapter: DatabaseAdapter,
        info: ConnectionInfo,
        *,
        llm: LLMClient | None = None,
        embedder: Embedder | None = None,
        store: StateStore | None = None,
        connection_name: str | None = None,
    ) -> None:
        self._config = config
        self._adapter = adapter
        self._info = info
        # A server names connections itself; a library names them by where they point.
        self._connection_id = connection_name or connection_id(config.read_dsn)
        self._llm = llm or _llm_client(config)
        self._embedder = embedder or _embedder(config)
        self._store = store or SqliteStateStore(_state_file(config.state_path))
        self._jobs = InProcessJobRunner(self._store, {INGEST: self._run_ingestion})
        self._lock = Lock()
        self._session: tuple[internal.Pipeline, Curator] | None = None
        self._confirm: Callable[[Estimate], bool] = lambda _: True
        self._on_progress: Callable[[Progress], None] = lambda _: None

    @classmethod
    def connect(
        cls,
        config: DbSayConfig | None = None,
        *,
        llm: LLMClient | None = None,
        embedder: Embedder | None = None,
        store: StateStore | None = None,
        settings_file: Path | None = None,
    ) -> Self:
        """Check the connection and the read credential, and return a client.

        Without `config`, settings come from DBSAY_* variables and `settings_file` (by default
        dbsay.toml in the current folder). Raises
        ConfigError, EgressBlocked, ConnectionFailed, and InsecureCredentials if the read
        credential can change data (unless `allow_insecure_read_credentials` is set). The error
        then carries a script that creates a select-only role.
        """
        config = config or DbSayConfig.load(settings_file)
        adapter = open_adapter(config.read_dsn, config.write_dsn, config.egress)
        info = adapter.check_connection()
        report = adapter.check_privileges(_schemas(config))
        if not report.safe and not config.allow_insecure_read_credentials:
            adapter.close()
            raise InsecureCredentials(
                f"the read credential {report.user} can do more than read: "
                + "; ".join(report.reasons),
                hint=report.fix_script,
            )
        return cls(config, adapter, info, llm=llm, embedder=embedder, store=store)

    # Ingestion

    def ingest(
        self,
        *,
        wait: bool = True,
        confirm: Callable[[Estimate], bool] | None = None,
        on_progress: Callable[[Progress], None] | None = None,
    ) -> JobStatus:
        """Read the schema, describe and index it, and make it the one questions use.

        A second run reuses every table whose structure didn't change, so it is fast and makes
        no model calls for them. `confirm` sees the estimate of model calls before any is made;
        returning False keeps the schema without new descriptions. With `wait=False` it runs in
        the background; `job()` reports progress and `ask()` raises IngestionIncomplete until
        it is done.
        """
        self._confirm = confirm or (lambda _: True)
        self._on_progress = on_progress or (lambda _: None)
        job_id = self._jobs.submit(INGEST, {"connection_id": self._connection_id})
        return self._jobs.wait(job_id) if wait else self._jobs.status(job_id)

    def refresh(self, *, wait: bool = True) -> JobStatus:
        """Read the schema again after it changed. Only changed tables cost anything."""
        return self.ingest(wait=wait)

    def job(self, job_id: str) -> JobStatus:
        return self._jobs.status(job_id)

    # Questions

    def ask(
        self,
        question: str,
        *,
        conversation_id: str | None = None,
        as_of: date | None = None,
        timezone: str = "UTC",
        week_starts: str = "monday",
        caller: str = "library",
        allowed_tables: frozenset[TableRef] | None = None,
        on_step: Callable[[Span], None] | None = None,
        trace_id: str | None = None,
    ) -> Result:
        """Answer a question, ask one back, refuse, or propose a change.

        `on_step` sees each stage (rewrite, retrieve, generate, execute ...) as it finishes, for
        showing progress; it runs on this thread and must not raise. `trace_id` names the trace
        in advance.

        `as_of` is the date that counts as today, by default today in `timezone`. With
        `conversation_id`, earlier questions of that conversation give the context for
        follow-ups like "and in May?". Raises IngestionIncomplete, BudgetExceeded,
        GenerationFailed, LLMUnavailable, QueryFailed and QueryTimeout.
        """
        calendar = _calendar(as_of, timezone, week_starts)
        outcome = self._ready().ask(
            question,
            calendar,
            conversation_id=conversation_id,
            caller=caller,
            allowed_tables=allowed_tables,
            budget=QuestionBudget(self._config.budget),
            on_step=on_step,
            trace_id=trace_id,
        )
        return _public(question, outcome)

    # Dashboards

    def plan_dashboard(
        self,
        request: str,
        *,
        answers: Sequence[FormAnswer] = (),
        skip_questions: bool = False,
        as_of: date | None = None,
        timezone: str = "UTC",
        caller: str = "library",
        allowed_tables: frozenset[TableRef] | None = None,
        trace_id: str | None = None,
    ) -> Form | DashboardPlan:
        """Plan charts for a request, or return up to five questions to ask first.

        Send the answers back with the same request to get the plan. No query runs; each
        chart's SQL has passed the guard. Raises IngestionIncomplete, BudgetExceeded,
        GenerationFailed and LLMUnavailable.
        """
        return self._ready().plan_dashboard(
            request,
            _calendar(as_of, timezone),
            answers=answers,
            skip_questions=skip_questions,
            caller=caller,
            allowed_tables=allowed_tables,
            budget=self._planning_budget(),
            trace_id=trace_id,
        )

    def edit_dashboard(
        self,
        request: str,
        charts: Sequence[CurrentChart],
        *,
        as_of: date | None = None,
        timezone: str = "UTC",
        caller: str = "library",
        allowed_tables: frozenset[TableRef] | None = None,
        trace_id: str | None = None,
    ) -> DashboardEdit:
        """Work out the changes a request makes to these charts. Nothing is saved or run."""
        return self._ready().edit_dashboard(
            request,
            charts,
            _calendar(as_of, timezone),
            caller=caller,
            allowed_tables=allowed_tables,
            budget=self._planning_budget(),
            trace_id=trace_id,
        )

    def _planning_budget(self) -> QuestionBudget:
        """Writing eight queries takes longer than writing one."""
        config = self._config.budget
        if config.question_deadline_s is None:
            return QuestionBudget(config)
        deadline = max(config.question_deadline_s, PLANNING_DEADLINE_S)
        return QuestionBudget(config.model_copy(update={"question_deadline_s": deadline}))

    # Writes

    def approve(
        self, write_request_id: str, sql_hash: str, approved_by: str = "library"
    ) -> WriteRequest:
        """Approve the statement whose hash the approver was shown.

        Raises ApprovalExpired, WriteConflict for another hash or a rejected request, and
        WritesDisabled without a write connection string.
        """
        return self._ready().approve_write(write_request_id, approved_by, sql_hash)

    def reject(self, write_request_id: str, rejected_by: str = "library") -> WriteRequest:
        return self._ready().reject_write(write_request_id, rejected_by)

    def execute_write(
        self,
        write_request_id: str,
        executed_by: str = "library",
        allowed_tables: frozenset[TableRef] | None = None,
    ) -> WriteRequest:
        """Run an approved write once. Running it again returns the first result.

        Raises ApprovalExpired, WriteConflict if the rows changed since the preview,
        WriteOutcomeUnknown if nobody can tell whether it was saved, and WritesDisabled.
        """
        return self._ready().execute_write(write_request_id, executed_by, allowed_tables)

    # Glossary, verified queries, feedback

    def terms(self) -> list[GlossaryTerm]:
        return self._knowledge().terms()

    def save_term(self, term: GlossaryTerm) -> None:
        """Add a business term, or replace the one with the same name."""
        self._knowledge().save_term(term)

    def remove_term(self, name: str) -> None:
        self._knowledge().remove_term(name)

    def verified_queries(self) -> list[VerifiedQuery]:
        return self._knowledge().verified_queries()

    def save_verified_query(self, query: VerifiedQuery) -> VerifiedQuery:
        """Add an approved question and SQL. Raises GuardRejected unless the SQL is a safe read."""
        return self._knowledge().save_verified_query(query)

    def remove_verified_query(self, query_id: str) -> None:
        self._knowledge().remove_verified_query(query_id)

    def feedback(self, trace_id: str, correct: bool) -> None:
        """Say whether an answer was right. Raises NotFound for an unknown trace."""
        self._knowledge().feedback(trace_id, correct)

    def promote(self, trace_id: str) -> VerifiedQuery:
        """Keep an answer marked correct as a verified query for similar questions."""
        return self._knowledge().promote(trace_id)

    def trace(self, trace_id: str) -> Trace | None:
        """What happened while a question was answered. print_trace() shows it as a tree."""
        return self._store.trace(trace_id)

    # Lifetime

    def close(self) -> None:
        """Stop background work and let go of the database and the state file."""
        self._jobs.shutdown()
        self._adapter.close()
        self._store.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def __repr__(self) -> str:
        info = self._info
        return f"DbSay({info.dialect} {info.database} as {info.user})"

    # Inside

    def _run_ingestion(self, payload: Mapping[str, Any], control: JobControl) -> str:
        def progress(update: Progress) -> None:
            control.report(update.done, update.total, update.stage, update.failed)
            self._on_progress(update)

        report = self._ingest_now(progress, control.should_stop)
        with self._lock:
            self._session = None  # the next question uses the new version
        return (
            f"{report.embedded} chunks embedded, {report.described} tables described,"
            f" {report.undescribed} without a description, {report.failed} without values"
        )

    def _ingest_now(
        self,
        on_progress: Callable[[Progress], None] = lambda _: None,
        should_stop: Callable[[], bool] = lambda: False,
    ) -> Any:  # noqa: ANN401 - IngestionReport, kept out of the public names
        settings = self._config.ingestion
        options = IngestionOptions(
            batch_tables=settings.describe_batch_tables,
            concurrency=settings.concurrency,
            sample_values=settings.sample_distinct_values,
            max_distinct=settings.max_distinct_values,
            sample_rows=settings.distinct_sample_rows,
        )
        with self._adapter.source(_schemas(self._config)) as source:
            return ingest(
                source,
                self._store,
                self._embedder,
                self._connection_id,
                llm=self._llm if settings.describe_tables else None,
                model=self._config.llm.small_model,
                options=options,
                confirm=self._confirm,
                on_progress=on_progress,
                should_stop=should_stop,
            )

    def _ready(self) -> internal.Pipeline:
        return self._current()[0]

    def _knowledge(self) -> Curator:
        return self._current()[1]

    def _current(self) -> tuple[internal.Pipeline, Curator]:
        """Build the pipeline for the active schema version on first use, and after ingestion."""
        with self._lock:
            if self._session is None:
                self._session = self._build()
            return self._session

    def _build(self) -> tuple[internal.Pipeline, Curator]:
        version = ready_version(self._store, self._connection_id)
        knowledge = KnowledgeBase(self._embedder, patterns=load_patterns(self._info.dialect))
        execution = self._config.execution
        flow = None
        if self._adapter.writes_enabled:
            limits = WriteLimits(
                statement_timeout_ms=execution.statement_timeout_ms,
                lock_timeout_ms=execution.write_lock_timeout_ms,
                approval_ttl_s=execution.approval_ttl_s,
                sample_rows=execution.preview_rows,
            )
            flow = WriteFlow(self._store, self._connection_id, self._adapter, limits)
        pipeline = internal.Pipeline(
            self._llm,
            self._catalog(version),
            self._retriever(version),
            knowledge,
            self._adapter,
            internal.PipelineConfig(
                model=self._config.llm.model,
                small_model=self._config.llm.small_model,
                dialect=self._info.dialect,
                default_schema=self._info.default_schema,
                limits=ReadLimits(execution.statement_timeout_ms, execution.row_cap),
                max_context_tokens=self._config.retrieval.max_context_tokens,
                connection_id=self._connection_id,
            ),
            store=self._store,
            refresher=_Reingest(self),
            writes=flow,
        )
        curator = Curator(
            self._store, self._connection_id, knowledge, lambda: pipeline.guard_context
        )
        return pipeline, curator

    def _catalog(self, version: str) -> internal.Catalog:
        return internal.Catalog(self._store.tables(version), self._store.relationships(version))

    def _retriever(self, version: str) -> Retriever:
        return Retriever(self._store, version, self._embedder, self._config.retrieval)


class _Reingest:
    """The pipeline's SchemaRefresher: ingestion again, which only redoes changed tables.

    It reads every table's structure, not only `tables`; hashes keep that cheap (LLD 9.7).
    """

    def __init__(self, client: DbSay) -> None:
        self._client = client

    def refresh(self, tables: frozenset[TableRef]) -> internal.Refreshed:
        client = self._client
        version = client._ingest_now().version_id
        return internal.Refreshed(client._catalog(version), client._retriever(version))


def _calendar(as_of: date | None, timezone: str, week_starts: str = "monday") -> Calendar:
    today = as_of or datetime.now(ZoneInfo(timezone)).date()
    return Calendar(as_of=today, timezone=timezone, week_starts=week_starts)


def _public(question: str, outcome: internal.Outcome) -> Result:
    """Turn what the pipeline returns into the public types. Every outcome has a trace id."""
    trace_id = outcome.trace_id or ""
    if isinstance(outcome, internal.Answer):
        draft, result = outcome.draft, outcome.result
        return Answer(
            question=question,
            rewritten_question=outcome.standalone_question,
            sql=draft.sql,
            explanation=draft.explanation,
            assumptions=outcome.assumptions,
            glossary_terms_used=outcome.glossary_terms,
            columns=result.columns,
            rows=tuple(result.rows),
            truncated=result.truncated,
            warnings=outcome.warnings,
            trace_id=trace_id,
        )
    if isinstance(outcome, InternalSchemaAnswer):
        return SchemaAnswer(
            question=question,
            rewritten_question=outcome.standalone_question,
            text=outcome.text,
            tables=tuple(map(str, outcome.tables)),
            follow_ups=outcome.follow_ups,
            trace_id=trace_id,
        )
    if isinstance(outcome, internal.Clarification):
        return Clarification(
            question=question,
            clarifying_question=outcome.clarifying_question,
            options=outcome.options,
            reason=outcome.reason,
            sql=outcome.sql,
            trace_id=trace_id,
        )
    if isinstance(outcome, InternalRefusal):
        return Refusal(question=question, reason=outcome.reason, trace_id=trace_id)
    request = outcome.request
    return WriteProposal(
        write_request_id=request.id,
        sql=request.sql,
        sql_hash=request.sql_hash,
        explanation=outcome.draft.explanation,
        affected_rows=request.preview.affected_rows,
        sample_rows=request.preview.sample_rows,
        cascades=request.preview.cascades,
        triggers=request.preview.triggers,
        expires_at=request.expires_at,
        trace_id=trace_id,
    )


def _llm_client(config: DbSayConfig) -> LLMClient:
    client: LLMClient = OpenAICompatClient(config.llm)
    return CachedLLMClient(client) if config.dev_llm_cache else client


def _embedder(config: DbSayConfig) -> Embedder:
    from dbsay.embeddings.fastembed_impl import FastEmbedder

    return FastEmbedder(config.embedding_model, batch_size=config.embedding_batch_size)


def _state_file(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    return directory / "state.sqlite"


def _schemas(config: DbSayConfig) -> list[str] | None:
    schemas = config.ingestion.include_schemas
    return list(schemas) if schemas is not None else None
