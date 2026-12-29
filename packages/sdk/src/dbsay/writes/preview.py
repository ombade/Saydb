"""Show what a write would do, without doing it (LLD 11.2)."""

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import psycopg
from sqlglot import exp

from dbsay.adapters.base import ReadLimits
from dbsay.adapters.sql.common import run_read
from dbsay.errors import DbSayError, GuardRejected
from dbsay.guard import GuardContext, GuardedQuery, check
from dbsay.guard.writes import DIALECT, Assignment, ParsedWrite, SampleColumn, preview_select
from dbsay.ingestion.pii import SAMPLE_SIZE, has_personal_name, has_personal_values, is_free_text
from dbsay.writes.database import translate
from dbsay.writes.hashing import hash_ids
from dbsay.writes.models import WriteLimits, WritePreview
from dbsay.writes.side_effects import SideEffects, find_side_effects

MASK = "<masked>"
MAX_TEXT = 200


def build_preview(
    connection: psycopg.Connection, write: ParsedWrite, context: GuardContext, limits: WriteLimits
) -> tuple[WritePreview, str]:
    """Return the preview and the hash of the affected primary keys.

    Needs an idle connection made with the read credential. Raises GuardRejected if the write
    touches too many rows, and QueryFailed or QueryTimeout if the preview query fails.
    """
    keys: list[tuple[Any, ...]] = []
    if write.kind == "insert":
        # The rows don't exist yet, so there are no keys to compare when the write runs.
        affected, samples = len(write.rows), _insert_samples(write, context, limits)
    else:
        affected, samples, keys = _affected(connection, write, context, limits)
    effects = _side_effects(connection, write, limits)
    preview = WritePreview(
        affected_rows=affected,
        sample_rows=tuple(samples),
        cascades=effects.cascades,
        triggers=effects.triggers,
    )
    return preview, hash_ids(write.primary_key, keys)


def guarded_select(select: exp.Select, context: GuardContext, max_rows: int) -> GuardedQuery:
    """Send a select made from a write through the guard, as a read."""
    decision = check(
        select.sql(dialect=DIALECT), replace(context, mode="read_only", row_cap=max_rows)
    )
    if decision.guarded is None:
        raise GuardRejected(f"the write can't be previewed: {'; '.join(decision.reasons)}")
    return decision.guarded


def _affected(
    connection: psycopg.Connection, write: ParsedWrite, context: GuardContext, limits: WriteLimits
) -> tuple[int, list[dict[str, Any]], list[tuple[Any, ...]]]:
    select, columns = preview_select(write, context)
    result = run_read(
        connection,
        guarded_select(select, context, limits.max_rows),
        ReadLimits(limits.statement_timeout_ms, limits.max_rows),
    )
    if result.truncated:
        raise GuardRejected(
            f"the write affects more than {limits.max_rows} rows, too many for a reviewed write",
            hint="Narrow the WHERE clause, or run it in batches.",
        )
    keys = [row[: len(write.primary_key)] for row in result.rows]
    personal = _personal_columns(write, context, columns, result.rows)
    samples = [_sample(row, columns, personal, write) for row in result.rows[: limits.sample_rows]]
    return len(result.rows), samples, keys


def _personal_columns(
    write: ParsedWrite,
    context: GuardContext,
    columns: Sequence[SampleColumn],
    rows: Sequence[tuple[Any, ...]],
) -> set[str]:
    """Return the columns to mask, by their names and by the values in the preview.

    `set nickname = email` puts an email address into a column with a harmless name, so a column
    is masked as well if its new value is computed from a personal one.
    """
    by_name = _personal_by_name(write, context)
    personal = set(by_name)
    for position, column in enumerate(columns):
        values = [row[position] for row in rows[:SAMPLE_SIZE] if isinstance(row[position], str)]
        if column.sources & by_name or has_personal_values(values):
            personal.add(column.name)
    return personal


def _personal_by_name(write: ParsedWrite, context: GuardContext) -> set[str]:
    return {
        name
        for name, data_type in context.tables[write.target].items()
        if has_personal_name(write.target.name, name, data_type) or is_free_text(name, data_type)
    }


def _sample(
    row: tuple[Any, ...], columns: Sequence[SampleColumn], personal: set[str], write: ParsedWrite
) -> dict[str, Any]:
    sample: dict[str, Any] = {}
    for value, column in zip(row, columns, strict=True):
        visible = shown(value, column.name in personal)
        if column.role in {"before", "after"}:
            sample.setdefault(column.name, {})[column.role] = visible
        else:
            sample[column.name] = visible
    for assignment in write.assignments:
        sample[assignment.column].setdefault("after", "DEFAULT")
    return sample


def _insert_samples(
    write: ParsedWrite, context: GuardContext, limits: WriteLimits
) -> list[dict[str, Any]]:
    personal = _personal_by_name(write, context)
    return [
        {item.column: shown(_literal(item), item.column in personal) for item in row}
        for row in write.rows[: limits.sample_rows]
    ]


def _literal(item: Assignment) -> str | None:
    if item.value is None:
        return "DEFAULT"
    if isinstance(item.value, exp.Null):
        return None
    if isinstance(item.value, exp.Literal):
        return item.value.name
    return item.value.sql(dialect=DIALECT)


def shown(value: Any, masked: bool) -> Any:  # noqa: ANN401 - whatever the driver returns
    """Return a value JSON can hold. An empty cell is shown even if the column is masked."""
    if value is None:
        return None
    if masked:
        return MASK
    if isinstance(value, bool | int):
        return value
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    text = str(value)
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "..."


def _side_effects(
    connection: psycopg.Connection, write: ParsedWrite, limits: WriteLimits
) -> SideEffects:
    changed = [assignment.column for assignment in write.assignments]
    failure: DbSayError
    try:
        with connection.transaction():
            return find_side_effects(connection, write.target, write.kind, changed)
    except psycopg.Error as error:
        failure = translate(error, limits)
    raise failure
