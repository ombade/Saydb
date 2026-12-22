"""The schema part of the prompt, best tables first, within a token budget (LLD 9.3)."""

from collections.abc import Sequence

from dbsay.guard import GuardContext
from dbsay.tools.schema_lookup import TableDetails, describe_table

TOKENS_PER_CHARACTER = 0.3  # English and SQL names, roughly


def estimate_tokens(text: str) -> int:
    return int(len(text) * TOKENS_PER_CHARACTER) + 1


def schema_context(
    tables: Sequence[TableDetails], context: GuardContext, max_tokens: int
) -> tuple[list[str], list[str]]:
    """Describe the permitted tables in full until the budget is used, then by name only.

    Returns the descriptions and the names that didn't fit, which the model can look up. The
    first table is always described in full, however long it is.
    """
    described: list[str] = []
    left_out: list[str] = []
    used = 0
    for details in tables:
        if not context.permits(details.table.ref):
            continue
        text = describe_table(details, context)
        cost = estimate_tokens(text)
        if described and used + cost > max_tokens:
            left_out.append(str(details.table.ref))
            continue
        described.append(text)
        used += cost
    return described, left_out
