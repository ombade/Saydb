"""validate_sql: ask the guard about a query before submitting it."""

from dbsay.guard import GuardContext, GuardDecision, check
from dbsay.security.untrusted import neutralise
from pydantic import BaseModel, Field

from proto.tools.base import Tool


class ValidateArguments(BaseModel):
    sql: str = Field(description="One complete SELECT statement")


def describe_rejection(decision: GuardDecision) -> str:
    """Say which rule failed and why. Reasons can quote names from the SQL and the schema."""
    return neutralise(f"rejected by rule {decision.rule}: {' '.join(decision.reasons)}")


def validate_sql(context: GuardContext) -> Tool[ValidateArguments]:
    def answer(arguments: ValidateArguments) -> str:
        decision = check(arguments.sql, context)
        if not decision.ok:
            return describe_rejection(decision)
        return "ok: the query passes every check. It was not run."

    return Tool(
        name="validate_sql",
        description=(
            "Check a query against the schema and the safety rules, including double counting."
            " It is not run. submit_sql does the same checks, so use this only when unsure."
        ),
        arguments=ValidateArguments,
        answer=answer,
    )
