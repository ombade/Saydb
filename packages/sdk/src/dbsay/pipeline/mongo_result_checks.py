"""The result checks of result_checks.py for MongoDB pipelines (LLD 9.8).

Only the stages of the pipeline itself are looked at, not those of pipelines inside it.
"""

import json
from collections.abc import Iterator, Mapping
from typing import Any

from dbsay.adapters.base import ReadResult
from dbsay.guard import GuardedQuery
from dbsay.models import DistinctValues, TableRef
from dbsay.types import ResultWarning

EXPLOSION_FACTOR = 2
GROUPS = ("$group", "$bucket", "$bucketAuto")
# After these a field name still means the collection's own field.
KEEPS_FIELDS = {"$match", "$sort", "$limit", "$skip", "$unwind", "$lookup"}

Stages = list[tuple[str, Any]]


def check_pipeline_result(
    guarded: GuardedQuery,
    result: ReadResult,
    *,
    row_estimates: Mapping[TableRef, int | None],
    distinct: Mapping[TableRef, Mapping[str, DistinctValues]],
) -> list[ResultWarning]:
    """The same five checks, in the same order of importance."""
    query = json.loads(guarded.sql)
    source = TableRef(schema=guarded.default_schema, name=query["collection"])
    # The last stage is the guard's own limit, unless the pipeline ends with a smaller one.
    stages: Stages = [next(iter(stage.items())) for stage in query["pipeline"]]
    if not result.rows:
        return list(_unseen_values(stages, source, distinct.get(source, {}))) or [
            ResultWarning(check="empty", message="No documents match.", blocking=False)
        ]
    return [
        *_row_explosion(stages, guarded, result, row_estimates),
        *_truncated_without_order(stages, result),
        *_null_aggregates(stages, result),
    ]


def _row_explosion(
    stages: Stages,
    guarded: GuardedQuery,
    result: ReadResult,
    row_estimates: Mapping[TableRef, int | None],
) -> Iterator[ResultWarning]:
    """Only for a $lookup that was unwound. A collection's own arrays rightly give more rows."""
    found = {options["as"] for name, options in stages if name == "$lookup"}
    opened = {
        (options["path"] if isinstance(options, dict) else options).removeprefix("$")
        for name, options in stages
        if name == "$unwind"
    }
    estimates = [row_estimates.get(table) for table in guarded.tables]
    known = [estimate for estimate in estimates if estimate]
    if not found or not opened <= found or not opened or len(known) < len(estimates):
        return
    if len(result.rows) > EXPLOSION_FACTOR * max(known):
        count = f"{'more than ' if result.truncated else ''}{len(result.rows)}"
        yield ResultWarning(
            check="row_explosion",
            message=f"The query returned {count} rows, but its largest collection has about"
            f" {max(known)}. A $lookup probably matches on the wrong field.",
            blocking=True,
        )


def _truncated_without_order(stages: Stages, result: ReadResult) -> Iterator[ResultWarning]:
    if result.truncated and not any(name in ("$sort", "$sortByCount") for name, _ in stages):
        yield ResultWarning(
            check="truncated_without_order",
            message=f"Only {len(result.rows)} rows are shown and the query doesn't sort, so"
            " which ones is arbitrary.",
            blocking=False,
        )


def _unseen_values(
    stages: Stages, source: TableRef, distinct: Mapping[str, DistinctValues]
) -> Iterator[ResultWarning]:
    """Values are only compared with a complete list. A partial one may be missing this value."""
    known = {path.replace("[]", ""): values for path, values in distinct.items()}
    seen = set()
    for name, options in stages:
        if name not in KEEPS_FIELDS:
            return
        for path, value in _wanted(options) if name == "$match" else ():
            values = known.get(path)
            if values is None or not values.complete or value in values.values:
                continue
            if (path, value) not in seen:
                seen.add((path, value))
                yield ResultWarning(
                    check="unseen_filter_value",
                    message=f"No documents match, and {source.name}.{path} is never"
                    f" '{value}'. Which value did you mean?",
                    blocking=True,
                    options=values.values,
                )


def _wanted(query: Mapping[str, Any]) -> Iterator[tuple[str, str]]:
    """Yield each field and text it has to equal: `{f: "x"}`, `{f: {"$in": ["x"]}}` and so on."""
    for name, value in query.items():
        if name in ("$and", "$or"):
            for part in value:
                yield from _wanted(part)
        elif not name.startswith("$"):
            options = value if isinstance(value, dict) else {"$eq": value}
            for wanted in [options.get("$eq"), *options.get("$in", [])]:
                if isinstance(wanted, str):
                    yield name, wanted


def _null_aggregates(stages: Stages, result: ReadResult) -> Iterator[ResultWarning]:
    """Looks at results that keep the name $group gave them. $sum gives 0 and not null."""
    groups = [options for name, options in stages if name in GROUPS]
    if not groups:
        return
    outputs = groups[-1].get("output", groups[-1])
    names = {name for name in outputs if name != "_id"}
    positions = [index for index, column in enumerate(result.columns) if column in names]
    if positions and all(row[index] is None for row in result.rows for index in positions):
        empty = ", ".join(result.columns[index] for index in positions)
        yield ResultWarning(
            check="null_aggregates",
            message=f"Every calculated value is empty ({empty}). The filters probably leave"
            " nothing to calculate from.",
            blocking=False,
        )
