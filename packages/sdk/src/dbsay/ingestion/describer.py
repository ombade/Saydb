"""Ask a model what tables are for (LLD 8.5), several tables per call.

A call per table would take days on a free plan for a schema with hundreds of tables. The price is
that a hostile comment shares a prompt with a few other tables. A description is only ever used as
untrusted text, so the worst it can do is make a table harder to find.
"""

from collections.abc import Iterable, Iterator, Mapping, Sequence

from pydantic import BaseModel, Field

from dbsay.config import BudgetConfig
from dbsay.llm import LLMClient, QuestionBudget
from dbsay.models import Relationship, TableRecord
from dbsay.prompts import load_prompt
from dbsay.security.untrusted import neutralise

PROMPT_VERSION = 1
BATCH_TABLES = 20
BATCH_CHARACTERS = 12_000  # about 4,000 tokens
MAX_COLUMNS = 40
MAX_VALUES = 8
MAX_SUMMARY = 300


class Description(BaseModel):
    table: str
    summary: str
    grain: str = ""
    business_terms: list[str] = Field(default_factory=list)


class Descriptions(BaseModel):
    tables: list[Description]


def batches(
    tables: Sequence[TableRecord],
    links: Mapping[tuple[str, str], str],
    max_tables: int = BATCH_TABLES,
) -> Iterator[dict[str, str]]:
    """Group the tables' texts by name into prompts of limited size."""
    batch: dict[str, str] = {}
    size = 0
    for table in tables:
        text = _text(table, links)
        if batch and (len(batch) >= max_tables or size + len(text) > BATCH_CHARACTERS):
            yield batch
            batch, size = {}, 0
        batch[str(table.ref)] = text
        size += len(text)
    if batch:
        yield batch


def link_names(relationships: Iterable[Relationship]) -> dict[tuple[str, str], str]:
    """Return the target table's name for each (table, column) that points at one."""
    return {
        (str(link.source), link.source_columns[0]): link.target.name
        for link in relationships
        if len(link.source_columns) == 1
    }


def describe(client: LLMClient, batch: Mapping[str, str], model: str | None) -> list[Description]:
    """Describe one batch. Tables the model left out or made up are missing from the result.

    Raises GenerationFailed and LLMUnavailable.
    """
    prompt = load_prompt("describe_tables", PROMPT_VERSION)
    message = prompt.message("user", tables=neutralise("\n\n".join(batch.values())))
    budget = QuestionBudget(BudgetConfig(question_deadline_s=None))
    response = client.complete([message], budget=budget, response_schema=Descriptions, model=model)
    assert isinstance(response.parsed, Descriptions)  # noqa: S101 - the client checked it
    return [
        found.model_copy(update={"summary": found.summary[:MAX_SUMMARY]})
        for found in response.parsed.tables
        if found.table in batch
    ]


def _text(table: TableRecord, links: Mapping[tuple[str, str], str]) -> str:
    """Names, types, links, comments and the sampled values of columns that aren't personal."""
    name = str(table.ref)
    columns = []
    for column in table.columns[:MAX_COLUMNS]:
        text = column.name
        if (name, column.name) in links:
            text += f" -> {links[name, column.name]}"
        elif column.distinct_values:
            text += f" [{', '.join(column.distinct_values[:MAX_VALUES])}]"
        else:
            text += f" {column.data_type}"
        if column.comment:
            text += f" ({column.comment})"
        columns.append(text)
    if len(table.columns) > MAX_COLUMNS:
        columns.append(f"and {len(table.columns) - MAX_COLUMNS} more columns")
    lines = [f"{table.kind} {name}"]
    if table.comment:
        lines.append(f"comment: {table.comment}")
    return "\n".join([*lines, f"columns: {', '.join(columns)}"])
