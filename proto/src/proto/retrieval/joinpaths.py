"""Find the tables that connect the ones retrieval picked (LLD 9.4)."""

from collections import defaultdict
from collections.abc import Iterable
from itertools import pairwise
from math import log
from typing import cast

import networkx as nx

from proto.guard.models import TableRef
from proto.ingest.models import Frozen, Relationship

DECLARED_WEIGHT = 1.0
CONFIRMED_WEIGHT = 1.1
INFERRED_WEIGHT = 1.5


class JoinPaths(Frozen):
    """Tables to add to the seeds, and the relationships that join them all.

    Two tables can be linked in several ways, as film is to language. All of them are listed,
    because only the question says which one is meant.
    """

    bridges: tuple[TableRef, ...]
    relationships: tuple[Relationship, ...]


def find_join_paths(
    relationships: Iterable[Relationship],
    seeds: Iterable[TableRef],
    *,
    max_bridge_tables: int = 5,
    hub_penalty: float = 0.5,
) -> JoinPaths:
    """Connect the seeds with few extra tables, avoiding ones that link to everything.

    Seeds with no path between them stay unconnected. So do seeds whose path needs more bridges
    than are left; a half-built path is never returned. The result doesn't depend on input order.
    """
    links = _links_by_pair(relationships)
    graph = _graph(links)
    wanted = sorted(set(seeds), key=_order)
    # Ties in the tree go to the pair that comes first, so the pairs must be added in order.
    closure: nx.Graph[TableRef] = nx.Graph()
    for (left, right), (cost, path) in _shortest_paths(graph, wanted, hub_penalty).items():
        closure.add_edge(left, right, weight=cost, path=path)
    tree = nx.minimum_spanning_edges(closure, algorithm="kruskal", data=True)

    bridges: set[TableRef] = set()
    used: set[tuple[TableRef, TableRef]] = set()
    for _, _, edge in tree:  # cheapest first
        path = edge["path"]
        needed = bridges | (set(path) - set(wanted))
        if len(needed) > max_bridge_tables:
            continue  # a later path may need no new tables
        bridges = needed
        used.update(_pair(left, right) for left, right in pairwise(path))
    return JoinPaths(
        bridges=tuple(sorted(bridges, key=_order)),
        relationships=tuple(link for pair in sorted(used, key=_pair_order) for link in links[pair]),
    )


def _shortest_paths(
    graph: "nx.Graph[TableRef]", seeds: list[TableRef], hub_penalty: float
) -> dict[tuple[TableRef, TableRef], tuple[float, list[TableRef]]]:
    chosen = set(seeds)

    def cost(_: TableRef, entered: TableRef, edge: dict[str, float]) -> float:
        # A seed is in the query anyway, so passing through it costs nothing extra even if it's
        # a hub. This also makes the cost of a path the same in both directions.
        if entered in chosen:
            return edge["weight"]
        return edge["weight"] + hub_penalty * log(1 + graph.degree(entered))

    paths = {}
    for position, left in enumerate(seeds):
        if left not in graph:
            continue
        # The stubs don't tell apart the calls with and without a target.
        costs, routes = cast(
            "tuple[dict[TableRef, float], dict[TableRef, list[TableRef]]]",
            nx.single_source_dijkstra(graph, left, weight=cost),
        )
        for right in seeds[position + 1 :]:
            if right in costs:
                paths[left, right] = costs[right], routes[right]
    return paths


def _links_by_pair(
    relationships: Iterable[Relationship],
) -> dict[tuple[TableRef, TableRef], list[Relationship]]:
    """Group by the two tables, whichever way the key points. Rejected guesses are dropped."""
    links: defaultdict[tuple[TableRef, TableRef], list[Relationship]] = defaultdict(list)
    for link in relationships:
        if link.confirmed is not False and link.source != link.target:
            links[_pair(link.source, link.target)].append(link)
    return {
        pair: sorted(
            links[pair],
            key=lambda link: (_weight(link), _order(link.source), link.source_columns),
        )
        for pair in sorted(links, key=_pair_order)
    }


def _graph(
    links: dict[tuple[TableRef, TableRef], list[Relationship]],
) -> "nx.Graph[TableRef]":
    graph: nx.Graph[TableRef] = nx.Graph()
    for (left, right), between in links.items():
        graph.add_edge(left, right, weight=_weight(between[0]))
    return graph


def _weight(link: Relationship) -> float:
    if link.kind == "declared":
        return DECLARED_WEIGHT
    return CONFIRMED_WEIGHT if link.confirmed else INFERRED_WEIGHT


def _order(table: TableRef) -> tuple[str, str]:
    return table.schema_, table.name


def _pair(left: TableRef, right: TableRef) -> tuple[TableRef, TableRef]:
    return (left, right) if _order(left) <= _order(right) else (right, left)


def _pair_order(pair: tuple[TableRef, TableRef]) -> tuple[tuple[str, str], tuple[str, str]]:
    return _order(pair[0]), _order(pair[1])
