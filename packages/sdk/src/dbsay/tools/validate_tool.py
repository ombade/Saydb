"""validate_sql and validate_pipeline: ask the guard about a query before submitting it."""

from typing import Any

from pydantic import BaseModel, Field

from dbsay.guard import GuardContext, GuardDecision, check
from dbsay.guard.mongo_query import write_query
from dbsay.security.untrusted import neutralise
from dbsay.tools.base import Tool


class ValidateArguments(BaseModel):
    sql: str = Field(description="One complete SELECT statement")


class PipelineArguments(BaseModel):
    collection: str = Field(description="The collection to start from")
    pipeline: list[dict[str, Any]] = Field(description="The stages of the aggregation")


def describe_rejection(decision: GuardDecision) -> str:
    """Say which rule failed and why. Reasons can quote names from the SQL and the schema."""
    return neutralise(f"rejected by rule {decision.rule}: {' '.join(decision.reasons)}")


def validate_sql(context: GuardContext) -> Tool[ValidateArguments]:
    def answer(arguments: ValidateArguments) -> str:
        return _verdict(arguments.sql, context)

    return Tool(
        name="validate_sql",
        description=(
            "Check a query against the schema and the safety rules, including double counting."
            " It is not run. submit_sql does the same checks, so use this only when unsure."
        ),
        arguments=ValidateArguments,
        answer=answer,
    )


def validate_pipeline(context: GuardContext) -> Tool[PipelineArguments]:
    """The same for MongoDB."""

    def answer(arguments: PipelineArguments) -> str:
        return _verdict(write_query(arguments.collection, arguments.pipeline), context)

    return Tool(
        name="validate_pipeline",
        description=(
            "Check a pipeline against the collections' fields and the safety rules, including"
            " double counting. It is not run. submit_pipeline does the same checks, so use this"
            " only when unsure."
        ),
        arguments=PipelineArguments,
        answer=answer,
    )


def _verdict(query: str, context: GuardContext) -> str:
    decision = check(query, context)
    if not decision.ok:
        return describe_rejection(decision)
    return "ok: the query passes every check. It was not run."
