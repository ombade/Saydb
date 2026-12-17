"""Find aggregates that count a row several times because of a join (LLD 10.1).

The question asked of every SUM, AVG and COUNT(column): within one group, can the row that holds
the value appear more than once? Keys answer it. Start with what is fixed inside a group:

1. the row the value comes from, so all of its columns;
2. the GROUP BY columns (PARTITION BY for a window), and columns compared with a constant.

Then follow keys and join equalities: a table whose key is fixed has a fixed row, and that row
fixes the columns joined to it. If every joined table ends up fixed, the value is counted once.
If a table is left over, its several rows repeat the value, and the aggregate is reported.

So avg(film.length) over film and film_category is reported, because a film has one row per
category. Grouped by category_id it isn't: the film and the category together are the key of
film_category. That is LLD 10.1 with the GROUP BY taken into account, and no table is special.

Decisions the LLD doesn't cover:

- Names. category.name isn't a key, so two categories could share one. Grouping by it is still
  accepted, on three conditions: the column is text, the query uses its table as a lookup (another
  table in the join points at its key), and its sampled values, if given, don't show that it
  repeats. Grouping by film.rating or rental.staff_id fixes nothing.
- COUNT(*) counts joined rows, normally the rows of the most detailed table. It is reported only
  if no table in the join has that role, as when customer is joined to both rental and payment.
  `count(*)` over customer and rental may have been meant as a count of customers, but the SQL
  can't show that.
- Only known facts count. A join that matches no key or shared foreign key, and a view, a table
  function or a set operation, whose keys are unknown, never lead to a report.
"""

from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope

from proto.guard.models import TableRef

if TYPE_CHECKING:  # proto.ingest.models imports this package, so a real import would be circular
    from proto.ingest.models import ForeignKey, RawTable
    from proto.ingest.sampling import DistinctValues

MAX_RELATIONS = 32  # nested CTEs can double the joined tables at each level
MAX_QUOTED = 120
REPEATABLE: tuple[type[exp.AggFunc], ...] = (
    exp.Sum,
    exp.Avg,
    exp.Count,
    exp.Stddev,
    exp.StddevSamp,
    exp.StddevPop,
    exp.Variance,
    exp.VariancePop,
)
TEXT_TYPES = ("text", "char", "varchar", "bpchar", "citext", "tinytext")
ROW_SOURCES = (exp.UDTF, exp.GenerateSeries, exp.ExplodingGenerateSeries)
ROW_SOURCE_NAMES = ("_elements", "_elements_text", "_each", "_each_text", "_to_table", "_matches")

# A column of a joined relation, or an expression if the first part is empty.
Node = tuple[str, str]


@dataclass(frozen=True)
class TableKeys:
    """What the schema says about the rows of one table."""

    columns: tuple[str, ...]
    keys: tuple[frozenset[str], ...] = ()
    references: tuple["ForeignKey", ...] = ()
    names: frozenset[str] = frozenset()  # text columns that may stand for their row

    @property
    def repeats(self) -> bool:
        """Whether a row that isn't pinned by a key is known to be one of several."""
        return bool(self.keys or self.references)


@dataclass(frozen=True)
class KeyFacts:
    """Keys and relationships of every known table. Build it with from_tables()."""

    tables: Mapping[TableRef, TableKeys]

    @classmethod
    def from_tables(
        cls,
        tables: Iterable["RawTable"],
        *,
        inferred: Mapping[TableRef, Iterable["ForeignKey"]] | None = None,
        distinct: Mapping[TableRef, Mapping[str, "DistinctValues"]] | None = None,
    ) -> "KeyFacts":
        """Read the keys out of introspected tables.

        `inferred` adds relationships that aren't declared, by the table that points at the
        other. `distinct` holds sampled values, which show that a text column such as a status
        repeats and so can't stand for its row.
        """
        facts = {}
        for table in tables:
            keys = [table.primary_key] if table.primary_key else []
            keys += [index.columns for index in table.indexes if index.unique and index.columns]
            references: tuple[ForeignKey, ...] = ()
            if table.kind == "table":  # a view may already hold one row per parent
                references = (*table.foreign_keys, *(inferred or {}).get(table.ref, ()))
            values = (distinct or {}).get(table.ref, {})
            facts[table.ref] = TableKeys(
                columns=tuple(column.name for column in table.columns),
                keys=tuple(dict.fromkeys(frozenset(key) for key in keys)),
                references=references,
                names=frozenset(
                    column.name
                    for column in table.columns
                    if column.data_type.lower().startswith((*TEXT_TYPES, "character"))
                    and not _is_repeated(values.get(column.name), table.row_estimate)
                ),
            )
        return cls(tables=facts)


def _is_repeated(values: "DistinctValues | None", row_estimate: int | None) -> bool:
    """The estimate can be out of date, so values have to repeat twice over to count."""
    if values is None:
        return False
    return not values.complete or (row_estimate or 0) > 2 * len(values.values)


def find_fanout(
    statement: exp.Expression,
    facts: KeyFacts,
    *,
    default_schema: str = "public",
    dialect: str = "postgres",
) -> list[str]:
    """Return one message per aggregate that a join makes count rows more than once.

    An empty list means nothing was found, not that the query is right. The statement isn't
    changed. Expects a read whose tables and columns the guard has already checked.
    """
    try:
        qualified = qualify(
            statement.copy(),
            schema=_schema_of(statement, facts, default_schema),
            dialect=dialect,
            db=default_schema,
            validate_qualify_columns=False,
            quote_identifiers=False,
        )
        scopes = traverse_scope(qualified)
    except SqlglotError:
        return []  # the column check reports what is wrong with it
    finder = _Finder(facts, scopes, default_schema, dialect)
    messages = [message for scope in scopes for message in finder.check(scope)]
    return list(dict.fromkeys(messages))


def _schema_of(
    statement: exp.Expression, facts: KeyFacts, default_schema: str
) -> dict[str, object]:
    """The columns of the statement's tables, in the form sqlglot takes."""
    schema: dict[str, dict[str, dict[str, str]]] = {}
    used = {table.name.lower() for table in statement.find_all(exp.Table)}
    for ref, table in facts.tables.items():
        if ref.name.lower() in used and table.columns:
            schema.setdefault(ref.schema_, {})[ref.name] = dict.fromkeys(table.columns, "unknown")
    return {**schema} or {default_schema: {}}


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


# The columns of a FROM item by name. None: any name, they are the relation's own.
Source = tuple[str, dict[str, Node] | None]


@dataclass
class ScopeGraph:
    """A SELECT's graph, with what is needed to read the SELECT's own expressions."""

    graph: JoinGraph
    prefix: str
    sources: dict[str, Source]
    dialect: str

    def node(self, expression: exp.Expr) -> Node:
        """Return the node for an expression, adding what its value depends on."""
        expression = expression.unalias().unnest()
        if isinstance(expression, exp.Column) and expression.table in self.sources:
            name, outputs = self.sources[expression.table]
            if outputs is None:
                return (name, expression.name)
            if expression.name in outputs:
                return outputs[expression.name]
        if isinstance(expression, exp.Coalesce):  # sqlglot's reading of a USING column
            parts = [self.node(part) for part in (expression.this, *expression.expressions)]
            if all(part in self.graph.same_as(parts[0]) for part in parts):
                return parts[0]
        node = ("", f"{self.prefix}{expression.sql(self.dialect)}")
        if node not in self.graph.reads:
            inputs = self.inputs(expression)
            self.graph.reads[node] = self._relations(inputs)
            if not expression.find(exp.Window, exp.AggFunc):
                self.graph.dependencies.append(Dependency(inputs, frozenset({node})))
        return node

    def inputs(self, expression: exp.Expr) -> frozenset[Node]:
        """The columns it reads here. Those of an enclosing query are constants, so left out."""
        return frozenset(
            self.node(column)
            for column in expression.find_all(exp.Column)
            if column.table in self.sources
        )

    def _relations(self, nodes: Iterable[Node]) -> frozenset[str]:
        return frozenset(name for node in nodes for name in self.graph.relations_of(node))

    def relations_read(self, expressions: Iterable[exp.Expr]) -> frozenset[str]:
        return self._relations(
            node for expression in expressions for node in self.inputs(expression)
        )

    def constants(self, condition: exp.Expr | None) -> Iterator[Node]:
        """Yield what the condition compares with a constant: `x = 1`, `x is null`, `x in (1)`."""
        for part in _conjuncts(condition):
            if isinstance(part, exp.EQ | exp.Is):
                sides = part.this, part.expression
            elif isinstance(part, exp.In) and len(part.expressions) == 1:
                sides = part.this, part.expressions[0]
            else:
                continue
            for side, other in (sides, sides[::-1]):
                if self.inputs(side) and not self.inputs(other):
                    yield self.node(side)

    def apply(self, condition: exp.Expr | None) -> None:
        """Record what a WHERE or ON condition says. An outer join's ON is read the same way."""
        constants = frozenset(self.constants(condition))
        if constants:
            self.graph.dependencies.append(Dependency(frozenset(), constants))
        for part in _conjuncts(condition):
            if isinstance(part, exp.EQ) and self.inputs(part.this) and self.inputs(part.expression):
                self.graph.equate(self.node(part.this), self.node(part.expression))
            elif isinstance(part, exp.GT | exp.GTE):
                self._bound(part.this, part.expression)
            elif isinstance(part, exp.LT | exp.LTE):
                self._bound(part.expression, part.this)
            elif isinstance(part, exp.Between):
                self._bound(part.this, part.args["low"])
                self._bound(part.args["high"], part.this)

    def _bound(self, greater: exp.Expr, smaller: exp.Expr) -> None:
        for side, value, bound in ((greater, smaller, "lower"), (smaller, greater, "upper")):
            if self.inputs(side) and self.inputs(value):
                for name in self.relations_read([value]) - self.relations_read([side]):
                    self.graph.bounds[name, self.node(side)].add(bound)


def _conjuncts(condition: exp.Expr | None) -> Iterator[exp.Expr]:
    if condition is None:
        return
    condition = condition.unnest()
    if isinstance(condition, exp.And):
        for part in condition.flatten():
            yield from _conjuncts(part)
    else:
        yield condition


class _Finder:
    def __init__(
        self, facts: KeyFacts, scopes: list[Scope], default_schema: str, dialect: str
    ) -> None:
        self._facts = facts
        self._default_schema = default_schema
        self._dialect = dialect
        self._scopes = {id(scope.expression): scope for scope in scopes}
        self._derived: dict[int, Relation] = {}

    def check(self, scope: Scope) -> Iterator[str]:
        """Yield a message for each aggregate of this SELECT that counts rows repeatedly."""
        if not isinstance(scope.expression, exp.Select):
            return
        aggregates = [node for node in scope.find_all(*REPEATABLE) if not _is_harmless(node)]
        if not aggregates:
            return
        try:
            view = self._read(scope)
        except TooManyRelations:
            return
        if len(view.graph.relations) < 2:
            return
        repeats = Repeats(view.graph)
        for aggregate in aggregates:
            yield from self._check_aggregate(aggregate, scope, view, repeats)

    def _check_aggregate(
        self, aggregate: exp.Expr, scope: Scope, view: ScopeGraph, repeats: Repeats
    ) -> Iterator[str]:
        outer = aggregate
        group: list[Node] = []
        if isinstance(outer.parent, exp.Filter):
            outer = outer.parent
            group += view.constants(outer.expression.this)
        window = outer.parent if isinstance(outer.parent, exp.Window) else None
        if window is not None:
            if _is_grouped(scope):
                return  # it runs over the groups, not over the joined rows
            group += [view.node(part) for part in window.args.get("partition_by") or ()]
        else:
            group += [view.node(part) for part in _group_columns(scope.expression)]
        values, condition = _counted(aggregate.this)
        group += view.constants(condition)
        text = outer.sql(self._dialect)
        text = text if len(text) <= MAX_QUOTED else f"{text[:MAX_QUOTED]}..."
        if values:
            read = view.relations_read(values)
            repeating = repeats.of(read, group) if read else []
            if repeating:
                yield _repeated_value(text, view.graph, sorted(read)[0], repeating[0], group)
        elif window is None:  # over a window, COUNT(*) counts the rows being shown
            choices = [(name, repeats.of({name}, group)) for name in view.graph.relations]
            name, repeating = min(choices, key=lambda choice: len(choice[1]))
            if repeating:
                yield _repeated_rows(text, view.graph, name, repeating[0])

    def _read(self, scope: Scope, graph: JoinGraph | None = None, prefix: str = "") -> ScopeGraph:
        """Build the graph of a SELECT, folding in subqueries that only filter and join."""
        graph = graph or JoinGraph()
        sources: dict[str, Source] = {}
        view = ScopeGraph(graph, prefix, sources, self._dialect)
        before = set(graph.relations)
        for alias, (_, source) in scope.selected_sources.items():
            name = f"{prefix}{alias}"
            if isinstance(source, Scope) and _is_plain(source):
                inner = self._read(source, graph, f"{name}/")
                sources[alias] = name, _outputs(source, inner)
            else:
                graph.add(name, self._relation(alias, source))
                sources[alias] = name, None
        where = scope.expression.args.get("where")
        view.apply(where.this if where else None)
        for join in scope.find_all(exp.Join):
            view.apply(join.args.get("on"))
        self._read_row_numbers(scope, view, frozenset(set(graph.relations) - before))
        return view

    def _read_row_numbers(self, scope: Scope, view: ScopeGraph, rows: frozenset[str]) -> None:
        """`row_number() over (partition by x)` and x together pick out one row, or one group."""
        group: frozenset[Node] = frozenset()
        if _is_grouped(scope):
            rows = frozenset()
            group = frozenset(map(view.node, _group_columns(scope.expression, every=True)))
        for projection in _projections(scope):
            window = projection.unalias()
            if isinstance(window, exp.Window) and isinstance(window.this, exp.RowNumber):
                parts = window.args.get("partition_by") or ()
                given = frozenset(map(view.node, (window, *parts)))
                view.graph.dependencies.append(Dependency(given, group, rows))

    def _relation(self, alias: str, source: exp.Expr | Scope) -> Relation:
        if isinstance(source, exp.Table):
            return self._table(alias, source)
        if isinstance(source, Scope) and isinstance(source.expression, exp.Lateral):
            # Its keys hold for one outer row only. A single row per outer row is all we can use.
            inner = self._scopes.get(id(source.expression.this.unnest()))
            derived = self._derive(inner) if inner else Relation(alias)
            single = frozenset() in derived.keys
            return Relation(alias, keys=(frozenset(),) if single else (), repeats=single)
        if isinstance(source, Scope):
            return replace(self._derive(source), label=alias)
        return Relation(alias)

    def _table(self, alias: str, table: exp.Table) -> Relation:
        ref = TableRef(schema=table.db or self._default_schema, name=table.name)
        label = alias if alias == table.name else f"{table.name} {alias}"
        known = self._facts.tables.get(ref)
        if known is None or isinstance(table.this, exp.Func):
            return Relation(label)
        entities = {
            (f"{key.target}{sorted(key.target_columns)}", _ordered(key)) for key in known.references
        }
        entities |= {(f"{ref}{sorted(key)}", tuple(sorted(key))) for key in known.keys}
        return Relation(label, known.keys, known.repeats, frozenset(entities), known.names)

    def _derive(self, scope: Scope) -> Relation:
        """Work out the keys of a subquery or CTE that can't be folded in, such as a GROUP BY."""
        found = self._derived.get(id(scope))
        if found is None:
            found = self._derived[id(scope)] = self._keys_of(scope)
        return found

    def _keys_of(self, scope: Scope) -> Relation:
        select = scope.expression
        if not isinstance(select, exp.Select) or _makes_rows(select):
            return Relation("")
        if _is_one(select.args.get("limit")):
            return Relation("", keys=(frozenset(),), repeats=True)
        view = self._read(scope)
        graph = view.graph
        outputs = _outputs(scope, view)
        rows, nodes = self._row_identity(scope, view, outputs)

        def identifies(names: Iterable[str]) -> bool:
            fixed_rows, fixed_nodes = graph.fixed((), [outputs[name] for name in names])
            return rows <= fixed_rows and all(
                node in fixed_nodes or node[0] in fixed_rows for node in nodes
            )

        keys = [frozenset({name}) for name in outputs if identifies([name])]
        if identifies(outputs):
            smallest = list(outputs)
            for name in outputs:
                rest = [other for other in smallest if other != name]
                if identifies(rest):
                    smallest = rest
            keys.append(frozenset(smallest))
        one_per_group = _is_grouped(scope) or select.args.get("distinct") is not None
        repeats = one_per_group or not graph.unknown()
        return Relation("", tuple(dict.fromkeys(keys)), repeats, _entities(graph, outputs))

    def _row_identity(
        self, scope: Scope, view: ScopeGraph, outputs: Mapping[str, Node]
    ) -> tuple[set[str], set[Node]]:
        """Return the relations and columns that tell one row of the subquery from another."""
        distinct = scope.expression.args.get("distinct")
        if distinct is not None and distinct.args.get("on") is not None:
            chosen = distinct.args["on"].unnest()
            parts = chosen.expressions or [chosen]
            return set(), {  # sqlglot writes a bare name here for a column of the select list
                view.node(part) if part.table else outputs.get(part.name, view.node(part))
                for part in parts
            }
        if distinct is not None:
            return set(), set(outputs.values())
        if _is_grouped(scope):
            return set(), set(map(view.node, _group_columns(scope.expression, every=True)))
        return set(view.graph.relations), set()


def _ordered(key: "ForeignKey") -> tuple[str, ...]:
    """A foreign key's columns in the alphabetical order of the columns they point at."""
    pairs = zip(key.target_columns, key.columns, strict=True)
    return tuple(column for _, column in sorted(pairs))


def _entities(
    graph: JoinGraph, outputs: Mapping[str, Node]
) -> frozenset[tuple[str, tuple[str, ...]]]:
    """What the inner relations point at, as far as the subquery passes those columns on."""
    exposed = {same: name for name, node in outputs.items() for same in graph.same_as(node)}
    return frozenset(
        (target, tuple(exposed[name, column] for column in columns))
        for name, relation in graph.relations.items()
        for target, columns in relation.entities
        if all((name, column) in exposed for column in columns)
    )


def _outputs(scope: Scope, view: ScopeGraph) -> dict[str, Node]:
    return {part.alias_or_name: view.node(part) for part in _projections(scope)}


def _projections(scope: Scope) -> list[exp.Expr]:
    select = scope.expression
    return list(select.selects) if isinstance(select, exp.Select) else []


def _is_plain(scope: Scope) -> bool:
    """Whether the rows are just joined and filtered, so the subquery can be read as a join."""
    select = scope.expression
    return (
        isinstance(select, exp.Select)
        and not any(select.args.get(part) for part in ("distinct", "limit", "offset"))
        and not _is_grouped(scope)
        and not _makes_rows(select)
    )


def _is_grouped(scope: Scope) -> bool:
    select = scope.expression
    return bool(select.args.get("group") or select.args.get("having")) or any(
        not isinstance(node.parent, exp.Window)
        and not (isinstance(node.parent, exp.Filter) and isinstance(node.parent.parent, exp.Window))
        for node in scope.find_all(exp.AggFunc)
    )


def _makes_rows(select: exp.Select) -> bool:
    """Whether the select list calls something like unnest(), which turns one row into several."""
    return any(
        isinstance(node, ROW_SOURCES)
        or (isinstance(node, exp.Anonymous) and node.name.lower().endswith(ROW_SOURCE_NAMES))
        for projection in select.selects
        for node in projection.walk()
    )


def _is_one(limit: exp.Expr | None) -> bool:
    if limit is None:
        return False
    count = limit.args.get("count") if isinstance(limit, exp.Fetch) else limit.expression
    ties = isinstance(limit, exp.Fetch) and "TIES" in limit.sql().upper()
    return isinstance(count, exp.Literal) and count.name == "1" and not ties


def _group_columns(select: exp.Expr, *, every: bool = False) -> list[exp.Expr]:
    """The GROUP BY columns that are set in every output row, or all of them.

    ROLLUP, CUBE and grouping sets add total rows in which the other columns are left out.
    """
    group = select.args.get("group")
    if group is None:
        return []
    totals = (exp.Rollup, exp.Cube, exp.GroupingSets)
    if not every and any(
        isinstance(part, totals) and not part.expressions for part in group.walk()
    ):
        return []  # MySQL's WITH ROLLUP applies to all of them
    columns: list[exp.Expr] = []
    for part in group.expressions:
        if isinstance(part, exp.GroupingSets):
            sets = [_listed(grouping) for grouping in part.expressions]
            for column in dict.fromkeys(column for grouping in sets for column in grouping):
                if every or all(column in grouping for grouping in sets):
                    columns.append(column)
        elif not isinstance(part, totals):
            columns.append(part)
        elif every:
            columns += [column for listed in part.expressions for column in _listed(listed)]
    return columns


def _listed(grouping: exp.Expr) -> list[exp.Expr]:
    """`(a, b)`, `(a)`, `a` and `()` as a list of columns."""
    return grouping.expressions if isinstance(grouping, exp.Tuple) else [grouping.unnest()]


def _is_harmless(aggregate: exp.Expr) -> bool:
    """DISTINCT drops the repeats. An aggregate of an aggregate runs over groups."""
    argument = aggregate.this
    return (
        argument is None
        or isinstance(argument, exp.Distinct)
        or argument.find(exp.AggFunc) is not None
    )


def _counted(argument: exp.Expr) -> tuple[list[exp.Expr], exp.Expr | None]:
    """Return the columns whose values are added up, and the condition for doing so.

    `case when c.name = 'Action' then f.length else 0 end` adds up film lengths where the name is
    Action. Columns that only appear in conditions aren't added up.
    """
    condition = None
    if isinstance(argument, exp.Case) and len(argument.args["ifs"]) == 1:
        rest = argument.args.get("default")
        if rest is None or isinstance(rest, exp.Null) or rest.name == "0":
            branch = argument.args["ifs"][0]
            condition = branch.this
            if argument.this is not None:
                condition = exp.EQ(this=argument.this.copy(), expression=branch.this.copy())
    return list(_value_columns(argument)), condition


def _value_columns(expression: exp.Expr) -> Iterator[exp.Expr]:
    if isinstance(expression, exp.Column):
        yield expression
        return
    parts: Iterable[exp.Expr] = expression.iter_expressions()
    if isinstance(expression, exp.Case):
        parts = [*expression.args["ifs"], expression.args.get("default") or exp.null()]
    elif isinstance(expression, exp.If):
        parts = [expression.args["true"], expression.args.get("false") or exp.null()]
    for part in parts:
        yield from _value_columns(part)


def _repeated_value(
    text: str, graph: JoinGraph, name: str, repeating: str, group: Iterable[Node]
) -> str:
    one, many = graph.relations[name].label, graph.relations[repeating].label
    message = (
        f"{text} is computed after a join in which one row of {one} matches several rows of"
        f" {many}, so its value is counted once for each of them. Aggregate {many} in a subquery"
        f" first, or compute this without joining {many}."
    )
    rows, columns = graph.fixed_by_group(group)
    _, columns = graph.fixed({name, *rows}, columns)
    for key in graph.relations[repeating].keys[:1]:  # the primary key, if it has one
        missing = sorted(column for column in key if (repeating, column) not in columns)
        if len(missing) < len(key):
            wanted = ", ".join(f"{many.split()[-1]}.{column}" for column in missing)
            return f"{message} If it should count once per {wanted}, group by that."
    return message


def _repeated_rows(text: str, graph: JoinGraph, name: str, repeating: str) -> str:
    one, many = graph.relations[name].label, graph.relations[repeating].label
    return (
        f"{text} counts combinations of rows: the join pairs each row of {one} with several"
        f" unrelated rows of {many}. Count each in its own subquery, or use COUNT(DISTINCT ...)"
        " on the key of what you are counting."
    )
