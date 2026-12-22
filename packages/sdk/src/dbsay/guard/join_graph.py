"""What keys and join conditions say about the rows of a join. Knows nothing about SQL syntax.

fanout.py fills the graph from a SELECT and asks it which tables repeat a row.
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

MAX_RELATIONS = 32  # nested CTEs can double the joined tables at each level

# A column of a joined relation, or an expression if the first part is empty.
Node = tuple[str, str]


@dataclass(frozen=True)
class Relation:
    """One joined table or subquery. Without `repeats`, nothing is known about its rows."""

    label: str
    keys: tuple[frozenset[str], ...] = ()
    repeats: bool = False
    # (what it points at, the columns that do), including the table's own keys
    entities: frozenset[tuple[str, tuple[str, ...]]] = frozenset()
    names: frozenset[str] = frozenset()


@dataclass
class Dependency:
    """Once all of `given` is fixed, so are these columns and relations."""

    given: frozenset[Node]
    nodes: frozenset[Node]
    relations: frozenset[str] = frozenset()


class TooManyRelations(Exception):
    pass


@dataclass
class JoinGraph:
    """The relations of one SELECT and what its conditions say about them."""

    relations: dict[str, Relation] = field(default_factory=dict)
    dependencies: list[Dependency] = field(default_factory=list)
    reads: dict[Node, frozenset[str]] = field(default_factory=dict)  # for expressions
    equal: dict[Node, set[Node]] = field(default_factory=dict)  # each node's set of equal nodes
    compared: dict[str, list[Node]] = field(default_factory=lambda: defaultdict(list))
    bounds: dict[tuple[str, Node], set[str]] = field(default_factory=lambda: defaultdict(set))

    def add(self, name: str, relation: Relation) -> None:
        if len(self.relations) >= MAX_RELATIONS:
            raise TooManyRelations
        self.relations[name] = relation

    def same_as(self, node: Node) -> set[Node]:
        return self.equal.get(node, {node})

    def equate(self, left: Node, right: Node) -> None:
        for node in (left, right):
            if node not in self.equal:
                self.compared[node[0]].append(node)
        merged = self.same_as(left) | self.same_as(right)
        self.equal.update(dict.fromkeys(merged, merged))

    def relations_of(self, node: Node) -> frozenset[str]:
        return frozenset({node[0]}) if node[0] else self.reads[node]

    def fixed(self, relations: Iterable[str], nodes: Iterable[Node]) -> tuple[set[str], set[Node]]:
        """Return every relation and column that is fixed once the given ones are.

        The columns of a fixed relation are only listed if they are compared with another one.
        """
        rows: set[str] = set()
        columns = {same for node in nodes for same in self.same_as(node)}
        found = set(relations)
        size = -1
        while found or size != len(rows) + len(columns):
            size = len(rows) + len(columns)
            rows |= found
            for node in [node for name in found for node in self.compared.get(name, ())]:
                columns |= self.same_as(node)
            found = {
                name
                for name, relation in self.relations.items()
                if name not in rows
                and any(all((name, column) in columns for column in key) for key in relation.keys)
            }
            for dependency in self.dependencies:
                if all(node in columns or node[0] in rows for node in dependency.given):
                    found |= dependency.relations - rows
                    for node in dependency.nodes - columns:
                        columns |= self.same_as(node)
        return rows, columns

    def fixed_by_group(self, group: Iterable[Node]) -> tuple[set[str], set[Node]]:
        """Like fixed(), and a name fixes the row of a lookup table (see the module docstring)."""
        rows, columns = self.fixed((), group)
        named = {
            name
            for name, relation in self.relations.items()
            if any((name, column) in columns for column in relation.names)
            and any(name in self.fixed({other}, ())[0] for other in self.relations if other != name)
        }
        return self.fixed(rows | named, columns)

    def unknown(self) -> set[str]:
        """Relations that must not lead to a report.

        Besides those without known keys: a price list joined on `sold_at between valid_from and
        valid_to` is meant to match once, and keys can't show whether it does.
        """
        ranged = {name for (name, _), sides in self.bounds.items() if len(sides) == 2}
        return ranged | {name for name, relation in self.relations.items() if not relation.repeats}

    def neighbours(self) -> dict[str, set[str]]:
        """Pairs of relations whose join matches a key, or foreign keys to the same table."""
        _, constants = self.fixed((), ())
        joined: defaultdict[tuple[str, str], set[str]] = defaultdict(set)  # (a, b) -> columns of a
        for nodes in {id(nodes): nodes for nodes in self.equal.values()}.values():
            for name, column in nodes:
                for other in nodes:
                    for other_name in self.relations_of(other) - {name}:
                        if name:
                            joined[name, other_name].add(column)
        found: dict[str, set[str]] = {name: set() for name in self.relations}
        for (one, many), columns in joined.items():
            known = columns | {column for owner, column in constants if owner == one}
            matches_key = any(key <= known for key in self.relations[one].keys)
            if matches_key or self._share_parent(one, many):
                found[one].add(many)
                found[many].add(one)
        return found

    def _share_parent(self, name: str, other: str) -> bool:
        return any(
            target == other_target
            and all(
                (other, other_column) in self.same_as((name, column))
                for column, other_column in zip(columns, other_columns, strict=True)
            )
            for target, columns in self.relations[name].entities
            for other_target, other_columns in self.relations[other].entities
        )


class Repeats:
    """Answers, for one finished graph, which relations repeat a row. Remembers its answers."""

    def __init__(self, graph: JoinGraph) -> None:
        self._graph = graph
        self._neighbours = graph.neighbours()
        self._unknown = graph.unknown()
        self._answers: dict[tuple[frozenset[str], frozenset[Node]], list[str]] = {}

    def of(self, start: Iterable[str], group: Iterable[Node]) -> list[str]:
        """Return the relations that repeat the starting rows within a group, nearest first."""
        question = frozenset(start), frozenset(group)
        if question not in self._answers:
            self._answers[question] = self._find(*question)
        return self._answers[question]

    def _find(self, start: frozenset[str], group: frozenset[Node]) -> list[str]:
        rows, columns = self._graph.fixed_by_group(group)
        fixed, _ = self._graph.fixed(start | rows | self._unknown, columns)
        reached = sorted(start)
        for name in reached:
            reached += sorted(self._neighbours[name] - set(reached))
        return [name for name in reached if name not in fixed]
