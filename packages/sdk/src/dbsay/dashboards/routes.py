"""Find the one way from a table to another along declared foreign keys (ADR 0011)."""

from collections.abc import Collection, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dbsay.guard import GuardContext
from dbsay.models import TableRef

if TYPE_CHECKING:
    from dbsay.models import ForeignKey

MAX_STEPS = 5


@dataclass(frozen=True)
class Step:
    """`column` of the table before holds a value of `key` in `table`."""

    column: str
    table: TableRef
    key: str


Route = tuple[Step, ...]


def only_route(
    sources: Collection[TableRef], goal: TableRef, context: GuardContext
) -> tuple[TableRef, Route] | None:
    """The source to start from and its route, or None if there is no route or more than one.

    `sources` are the tables one SELECT reads. A route through another of them is left out: that
    table has its own, shorter one. A foreign key straight to the goal beats every detour,
    because it is what the row says about itself.

    Tables the caller may not read count too, so that nobody takes the one route they can see
    for the only one. The route returned has none of them.
    """
    if len(set(sources)) != len(sources):
        return None  # the same table twice: either could be meant
    found: list[tuple[TableRef, Route]] = []
    for source in sources:
        others = frozenset(sources) - {source}
        routes = [
            route
            for route in _routes(source, goal, context, frozenset({source}))
            if not others.intersection(step.table for step in route[:-1])
        ]
        direct = [route for route in routes if len(route) == 1]
        found.extend((source, route) for route in (direct or routes))
        if len(found) > 1:
            return None
    if not found or not all(context.permits(step.table) for step in found[0][1]):
        return None
    return found[0]


def _routes(
    table: TableRef, goal: TableRef, context: GuardContext, seen: frozenset[TableRef]
) -> Iterator[Route]:
    """Every route that goes from a row to the one row it belongs to, and may end by crossing a
    table that pairs two others, such as film_category."""
    left = MAX_STEPS - len(seen) + 1
    if left < 1:
        return
    for key in _keys(table, context):
        step = Step(key.columns[0], key.target, key.target_columns[0])
        if key.target == goal:
            yield (step,)
        elif key.target not in seen:
            for rest in _routes(key.target, goal, context, seen | {key.target}):
                yield (step, *rest)
    if left < 2:
        return
    for pair in context.tables:
        if pair in seen or pair == goal or not _is_pairing(pair, context):
            continue
        keys = _keys(pair, context)
        for back in (key for key in keys if key.target == table):
            for on in (key for key in keys if key.target == goal):
                yield (
                    Step(back.target_columns[0], pair, back.columns[0]),
                    Step(on.columns[0], goal, on.target_columns[0]),
                )


def _keys(table: TableRef, context: GuardContext) -> list["ForeignKey"]:
    facts = context.key_facts.tables.get(table) if context.key_facts else None
    # A key of several columns would need more than one `in`.
    return [key for key in facts.references if len(key.columns) == 1] if facts else []


def _is_pairing(table: TableRef, context: GuardContext) -> bool:
    """Whether the table's key is exactly its two foreign keys."""
    facts = context.key_facts.tables.get(table) if context.key_facts else None
    keys = _keys(table, context)
    return (
        facts is not None
        and len(keys) == 2
        and frozenset(key.columns[0] for key in keys) in facts.keys
    )
