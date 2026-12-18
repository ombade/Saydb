"""The baseline: the whole schema in one prompt, one answer, no second try (P1-07).

Everything later (retrieval, clarification, tools) has to score better than this.
"""

import re
from collections.abc import Iterable

from dbsay.adapters.sql.introspect_pg import introspect_postgres
from dbsay.config import BudgetConfig
from dbsay.errors import DbSayError, LLMUnavailable
from dbsay.llm import CachedLLMClient, LLMClient, Message, OpenAICompatClient, QuestionBudget
from dbsay.models import RawTable
from dbsay.prompts import load_prompt
from dbsay.security.untrusted import neutralise, one_line

from proto.config import load_settings
from proto.db import connect_postgres
from proto.evals.models import Answer, Ask, Error, SystemInfo, Usage
from proto.evals.systems import LoadedSystem, SystemOptions
from proto.llm_config import LLM_CACHE, load_llm_config

PROMPT_VERSION = 1
DIALECTS = {"postgres": "PostgreSQL", "mysql": "MySQL"}
CODE_BLOCK = re.compile(r"```(?:\w+)?\s*\n(.*?)```", re.DOTALL)


def describe_tables(tables: Iterable[RawTable]) -> str:
    """Write the tables out as text: columns, types, keys and comments.

    A comment can't close the untrusted block it is put in.
    """
    return neutralise("\n\n".join(_describe(table) for table in tables))


def _describe(table: RawTable) -> str:
    links = {
        source: f"references {key.target}({target})"
        for key in table.foreign_keys
        for source, target in zip(key.columns, key.target_columns, strict=True)
    }
    lines = [_with_comment(f"{table.kind} {table.ref}", table.comment)]
    for column in table.columns:
        parts = [f"  {column.name} {column.data_type}"]
        if column.name in table.primary_key:
            parts.append("primary key")
        if column.name in links:
            parts.append(links[column.name])
        lines.append(_with_comment(", ".join(parts), column.comment))
    return "\n".join(lines)


def _with_comment(text: str, comment: str | None) -> str:
    return f"{text} -- {one_line(comment)}" if comment else text


def extract_sql(reply: str) -> str:
    """Return the first code block, or the whole reply if there is none."""
    block = CODE_BLOCK.search(reply)
    return (block[1] if block else reply).strip()


class FullSchemaBaseline:
    def __init__(self, client: LLMClient, tables: Iterable[RawTable], model: str | None) -> None:
        self._client = client
        self._tables = describe_tables(tables)
        self._model = model
        self._prompt = load_prompt("baseline", PROMPT_VERSION)

    def __call__(self, request: Ask) -> Answer | Error:
        # No deadline: on the free tier most of the time goes into waiting for the rate limit.
        budget = QuestionBudget(BudgetConfig(question_deadline_s=None))
        messages = [
            self._prompt.message(
                "system",
                dialect=DIALECTS[request.dialect],
                as_of=request.as_of.isoformat(),
                timezone=request.timezone,
                week_starts=request.week_starts.capitalize(),
                tables=self._tables,
            ),
            Message(role="user", content=request.question),
        ]
        try:
            reply = self._client.complete(messages, budget=budget, model=self._model)
        except LLMUnavailable:
            raise
        except DbSayError as error:
            return Error(message=f"{error.code}: {error.message}")
        usage = Usage(
            llm_calls=reply.llm_calls,
            input_tokens=reply.input_tokens,
            output_tokens=reply.output_tokens,
            latency_ms=reply.latency_ms,
        )
        return Answer(sql=extract_sql(reply.text), usage=usage)


def full_schema(options: SystemOptions) -> LoadedSystem:
    """Build the baseline for `python -m proto.evals --system proto.baseline:full_schema`."""
    config = load_llm_config()
    client: LLMClient = OpenAICompatClient(config)
    if options.cache:
        client = CachedLLMClient(client, LLM_CACHE)
    database = options.dataset.header.db
    if database == "sakila":
        raise ValueError("the baseline only knows Postgres so far")
    with connect_postgres(load_settings(), database) as connection:
        tables = list(introspect_postgres(connection, ["public"]))
    return LoadedSystem(
        ask=FullSchemaBaseline(client, tables, options.model),
        info=SystemInfo(
            name="full-schema baseline",
            model=options.model or config.model,
            prompt_versions={"baseline": f"v{PROMPT_VERSION}"},
        ),
    )
