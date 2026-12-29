"""The whole pipeline as a system to evaluate, in the variants phase 1 compares.

    make eval ARGS="--system dbsay.evals.ours:with_tools --cache"

The database has to be ingested first: python -m dbsay.evals.ingest pagila
"""

from collections.abc import Callable
from dataclasses import replace
from functools import partial

import psycopg

from dbsay.adapters.base import DatabaseAdapter, ReadLimits
from dbsay.adapters.sql.mysql import MySQLAdapter
from dbsay.adapters.sql.postgres import PostgresAdapter
from dbsay.config import BudgetConfig
from dbsay.embeddings.fastembed_impl import FastEmbedder
from dbsay.errors import DbSayError, LLMUnavailable
from dbsay.evals.dataset import load_glossary, load_verified_queries
from dbsay.evals.leakage import find_leaks
from dbsay.evals.local import (
    LLM_CACHE,
    REPO_ROOT,
    connect_mysql,
    connect_postgres,
    load_llm_config,
    load_settings,
    shop_adapter,
)
from dbsay.evals.models import Answer, Ask, Clarification, Error, SystemInfo, Usage
from dbsay.evals.systems import LoadedSystem, SystemOptions
from dbsay.llm import CachedLLMClient, LLMClient, OpenAICompatClient, QuestionBudget
from dbsay.models import GlossaryTerm
from dbsay.pipeline.generate import SYSTEM_PROMPT_VERSION, Example, Refusal
from dbsay.pipeline.orchestrator import Answer as PipelineAnswer
from dbsay.pipeline.orchestrator import Catalog, Pipeline, PipelineConfig, WriteProposal
from dbsay.pipeline.structure import SchemaAnswer
from dbsay.pipeline.understand import COMPLETENESS_VERSION, Calendar
from dbsay.retrieval.hybrid import Retriever
from dbsay.retrieval.knowledge import KnowledgeBase
from dbsay.store.sqlite import SqliteStateStore
from dbsay.tools import load_patterns

STATE = REPO_ROOT / ".cache" / "state"
ROW_CAP = 10_000  # the gold queries get the same


def build_pipeline(
    options: SystemOptions,
    config: PipelineConfig,
    *,
    glossary: bool = True,
    copy: tuple[str, Callable[[], psycopg.Connection]] | None = None,
) -> Pipeline:
    """Build the pipeline on an ingested sample database.

    `copy` names a throwaway Postgres copy of the dataset's database and how to connect to it;
    its schema is read from the store under that name, while the glossary and verified queries
    stay the dataset's. Raises ValueError if the database isn't ingested or a verified query is
    an eval question.
    """
    database = options.dataset.header.db
    name = copy[0] if copy else database
    store = SqliteStateStore(STATE / f"{name}.sqlite")
    version = store.active_version(name)
    if version is None:
        raise ValueError(f"{name} is not ingested yet: python -m dbsay.evals.ingest {name}")
    settings = load_settings()
    database_adapter: DatabaseAdapter
    if copy:
        database_adapter = PostgresAdapter(copy[1])
    elif database == "sakila":
        config = replace(config, dialect="mysql", default_schema="sakila")
        database_adapter = MySQLAdapter(partial(connect_mysql, settings))
    elif database == "shop":
        config = replace(config, dialect="mongodb", default_schema="shop")
        database_adapter = shop_adapter(settings)
    else:
        database_adapter = PostgresAdapter(partial(connect_postgres, settings, database))
    embedder = FastEmbedder()
    verified = load_verified_queries(database)
    leaks = find_leaks(embedder, verified, options.dataset.questions)
    if leaks:
        raise ValueError(f"verified queries that give away eval questions: {leaks}")
    terms = [
        GlossaryTerm(**entry.model_dump(include=set(GlossaryTerm.model_fields)))
        for entry in load_glossary(database)
    ]
    llm_config = load_llm_config()
    client: LLMClient = OpenAICompatClient(llm_config)
    if options.cache:
        client = CachedLLMClient(client, LLM_CACHE)
    return Pipeline(
        client,
        Catalog(store.tables(version), store.relationships(version)),
        Retriever(store, version, embedder),
        KnowledgeBase(
            embedder,
            terms if glossary else (),
            [Example(question=query.question, sql=query.sql) for query in verified],
            patterns=load_patterns(config.dialect),
        ),
        database_adapter,
        replace(config, small_model=config.small_model or llm_config.small_model),
    )


def _load(name: str, options: SystemOptions, *, tools: bool, glossary: bool = True) -> LoadedSystem:
    prompt = "generate_pipeline" if options.dataset.header.db == "shop" else "generate_system"
    config = PipelineConfig(model=options.model, tools=tools, limits=ReadLimits(row_cap=ROW_CAP))
    pipeline = build_pipeline(options, config, glossary=glossary)

    def ask(request: Ask) -> Answer | Clarification | Error:
        # No deadline: on the free plan most of the time goes into waiting for the rate limit.
        budget = QuestionBudget(BudgetConfig(question_deadline_s=None))
        calendar = Calendar(
            as_of=request.as_of, timezone=request.timezone, week_starts=request.week_starts
        )
        try:
            outcome = pipeline.ask(request.question, calendar, budget=budget)
        except LLMUnavailable:
            raise
        except DbSayError as error:
            return Error(message=f"{error.code}: {error.message}", usage=_usage(budget))
        if isinstance(outcome, PipelineAnswer):
            return Answer(sql=outcome.draft.sql, usage=_usage(budget))
        if isinstance(outcome, Refusal):
            return Error(message=f"cannot answer: {outcome.reason}", usage=_usage(budget))
        if isinstance(outcome, SchemaAnswer):
            return Error(message="answered from the schema, without SQL", usage=_usage(budget))
        if isinstance(outcome, WriteProposal):
            # Evals build the pipeline without writes, so this means a write slipped through.
            return Error(message="proposed a write", usage=_usage(budget))
        return Clarification(clarifying_question=outcome.clarifying_question, usage=_usage(budget))

    return LoadedSystem(
        ask=ask,
        info=SystemInfo(
            name=name,
            model=options.model or load_llm_config().model,
            embedding_model=FastEmbedder().model_name,
            prompt_versions={
                "completeness": f"v{COMPLETENESS_VERSION}",
                prompt: f"v{SYSTEM_PROMPT_VERSION}",
            },
        ),
    )


def _usage(budget: QuestionBudget) -> Usage:
    return Usage(
        llm_calls=budget.llm_calls,
        input_tokens=budget.input_tokens,
        output_tokens=budget.output_tokens,
        latency_ms=budget.latency_ms,
    )


def with_tools(options: SystemOptions) -> LoadedSystem:
    return _load("pipeline, tools on", options, tools=True)


def without_tools(options: SystemOptions) -> LoadedSystem:
    return _load("pipeline, tools off", options, tools=False)


def without_glossary(options: SystemOptions) -> LoadedSystem:
    return _load("pipeline, no glossary", options, tools=True, glossary=False)
