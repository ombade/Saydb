"""Build changed copies of a database, so a query that is right by luck on one gives itself away.

Each variant is a schema next to the original, with the same tables, keys and views. It loses some
rows, gains others and has its dates moved. The gold SQL is run on the variant too, so its answer
changes along with the data. The admin user builds variants; `dbsay_read` can only read them.
"""

import logging
import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from graphlib import TopologicalSorter

import psycopg
from psycopg import sql

from dbsay.evals.local import USERS

logger = logging.getLogger(__name__)

BASE_SCHEMA = "public"
DEFAULT_PREFIX = "variant"
DEFAULT_SEED = 20221216
MAX_ATTEMPTS = 25
PREFIX = re.compile(r"[a-z][a-z0-9_]{0,40}")
# Written on every schema built here. Nothing without it is ever dropped.
MARKER = "dbsay eval variant"


@dataclass(frozen=True)
class TableRule:
    """How one table changes. A row also goes when a row it points to is gone."""

    key: tuple[str, ...]
    delete: float = 0.0
    duplicate: float = 0.0  # needs a single integer key; the copy gets a new one
    keep: str = "false"  # SQL condition for rows that are never deleted on their own account
    shift: tuple[str, ...] = ()  # moved together, so the time between them stays the same


@dataclass(frozen=True)
class VariantRules:
    """`ties` holds queries that return true when a question has no single right answer."""

    tables: Mapping[str, TableRule]
    shift_days: int
    ties: tuple[str, ...] = ()


# Films and customers are in no "fact table", but without changes to them 10 of the questions on a
# single table would have the same answer everywhere. They lose fewer rows because each one takes
# its rentals and payments with it.
#
# The rows kept are the ones questions name (pg-022, pg-023, pg-030, pg-042), and the films that
# share the top length: pg-003 asks for ten and there are exactly ten.
PAGILA = VariantRules(
    tables={
        "film": TableRule(
            key=("film_id",),
            delete=0.05,
            keep="title in ('ACADEMY DINOSAUR', 'ALADDIN CALENDAR')"
            " or length = (select max(length) from film)",
        ),
        "customer": TableRule(key=("customer_id",), delete=0.05, keep="customer_id = 148"),
        "inventory": TableRule(key=("inventory_id",), delete=0.1, duplicate=0.05),
        "film_actor": TableRule(key=("actor_id", "film_id"), delete=0.1),
        "film_category": TableRule(key=("film_id", "category_id"), delete=0.1),
        "rental": TableRule(
            key=("rental_id",), delete=0.1, duplicate=0.05, shift=("rental_date", "return_date")
        ),
        "payment": TableRule(
            key=("payment_id",), delete=0.1, duplicate=0.05, shift=("payment_date",)
        ),
    },
    shift_days=3,
    ties=(
        # pg-048, the top film
        "select count(*) > 1 from (select rank() over (order by count(*) desc) as place"
        " from rental join inventory using (inventory_id) group by film_id) films where place = 1",
        # pg-058, the customer with the most rentals
        "select count(*) > 1 from (select rank() over (order by count(*) desc) as place"
        " from rental group by customer_id) customers where place = 1",
        # pg-016, the top 5 customers by amount: a tie between places 5 and 6
        "select count(*) > 5 from (select rank() over (order by sum(amount) desc) as place"
        " from payment group by customer_id) customers where place <= 5",
    ),
)
RULES: Mapping[str, VariantRules] = {"pagila": PAGILA}


@dataclass(frozen=True)
class _ForeignKey:
    table: str
    columns: tuple[str, ...]
    parent: str
    parent_columns: tuple[str, ...]


@dataclass(frozen=True)
class _Structure:
    tables: tuple[str, ...]  # parents before children
    foreign_keys: tuple[_ForeignKey, ...]
    domains: tuple[str, ...]
    enums: tuple[tuple[str, tuple[str, ...]], ...]  # name and labels
    enum_columns: tuple[tuple[str, str, str], ...]  # table, column, enum
    views: tuple[tuple[str, str], ...]


def variant_names(count: int, prefix: str = DEFAULT_PREFIX) -> tuple[str, ...]:
    """Return the schema names. Raises ValueError for a prefix that isn't a plain name."""
    if not PREFIX.fullmatch(prefix):
        raise ValueError(f"variant prefix {prefix!r} must be lower-case letters, digits and _")
    return tuple(f"{prefix}_{number}" for number in range(1, count + 1))


def create_variants(
    admin: psycopg.Connection,
    rules: VariantRules,
    *,
    count: int,
    as_of: date,
    seed: int = DEFAULT_SEED,
    prefix: str = DEFAULT_PREFIX,
) -> tuple[str, ...]:
    """Build schemas <prefix>_1..count, replacing older ones, and return their names.

    The same seed, data and rules give the same rows. All schemas appear in one commit or not at
    all. Raises RuntimeError if a schema of that name exists that this module didn't build.
    """
    names = variant_names(count, prefix)
    with admin.transaction():
        admin.execute("set local timezone = 'UTC'")
        admin.execute("set local client_min_messages = warning")
        structure = _read_structure(admin)
        for number, name in enumerate(names, start=1):
            _build_without_ties(admin, rules, structure, name, as_of, f"{seed}:{number}")
    return names


def drop_variants(admin: psycopg.Connection, prefix: str = DEFAULT_PREFIX) -> tuple[str, ...]:
    """Drop every variant with this prefix, however many there are, and return their names."""
    variant_names(0, prefix)
    with admin.transaction():
        rows = admin.execute(
            "select nspname from pg_namespace"
            " where nspname ~ %s and obj_description(oid, 'pg_namespace') = %s order by nspname",
            [f"^{prefix}_[0-9]+$", MARKER],
        ).fetchall()
        for (name,) in rows:
            _drop_schema(admin, name)
    return tuple(name for (name,) in rows)


@contextmanager
def temporary_variants(
    admin: psycopg.Connection,
    rules: VariantRules,
    *,
    count: int,
    as_of: date,
    seed: int = DEFAULT_SEED,
    prefix: str = DEFAULT_PREFIX,
) -> Iterator[tuple[str, ...]]:
    """Build the variants for the length of a `with` block and drop them after it.

    Holds a lock meanwhile, or a second run would replace the schemas the first is reading.
    Raises RuntimeError if another run has the lock, ValueError if the connection isn't in
    autocommit mode, because then no other connection would see the schemas.
    """
    if not admin.autocommit:
        raise ValueError("temporary_variants needs an autocommit connection")
    lock = f"{MARKER} {prefix}"
    row = admin.execute("select pg_try_advisory_lock(hashtext(%s))", [lock]).fetchone()
    if row is None or not row[0]:
        raise RuntimeError(f"another run is using the {prefix}_* schemas; wait or use --prefix")
    try:
        yield create_variants(admin, rules, count=count, as_of=as_of, seed=seed, prefix=prefix)
    finally:
        drop_variants(admin, prefix)
        admin.execute("select pg_advisory_unlock(hashtext(%s))", [lock])


def _build_without_ties(
    admin: psycopg.Connection,
    rules: VariantRules,
    structure: _Structure,
    name: str,
    as_of: date,
    seed: str,
) -> None:
    """Build with a new seed until no question has two right answers."""
    for attempt in range(MAX_ATTEMPTS):
        _drop_schema(admin, name)
        _SchemaBuilder(admin, rules, structure, name, as_of, f"{seed}:{attempt}").build()
        if not any(_is_true(admin, query) for query in rules.ties):
            logger.info("built variant", extra={"schema": name, "attempts": attempt + 1})
            return
    raise RuntimeError(f"no variant without ties in {MAX_ATTEMPTS} attempts; change the seed")


def _is_true(admin: psycopg.Connection, query: str) -> bool:
    row = admin.execute(query.encode()).fetchone()
    return bool(row and row[0])


def _drop_schema(admin: psycopg.Connection, name: str) -> None:
    row = admin.execute(
        "select obj_description(oid, 'pg_namespace') from pg_namespace where nspname = %s", [name]
    ).fetchone()
    if row is None:
        return
    if row[0] != MARKER:
        raise RuntimeError(f"schema {name} exists but is not an eval variant; not touching it")
    admin.execute(sql.SQL("drop schema {} cascade").format(sql.Identifier(name)))


class _SchemaBuilder:
    """Builds one variant. Leaves search_path on it until the transaction ends."""

    def __init__(
        self,
        admin: psycopg.Connection,
        rules: VariantRules,
        structure: _Structure,
        name: str,
        as_of: date,
        seed: str,
    ) -> None:
        self.admin = admin
        self.rules = rules
        self.structure = structure
        self.name = name
        self.as_of = as_of
        self.seed = seed

    def build(self) -> None:
        schema = sql.Identifier(self.name)
        self._run("create schema {}", schema)
        self._run("comment on schema {} is {}", schema, sql.Literal(MARKER))
        for name in self.structure.domains:
            self._run("create domain {} as {}", self._new(name), _base(name))
        for name, labels in self.structure.enums:
            self._run(
                "create type {} as enum ({})",
                self._new(name),
                sql.SQL(", ").join(map(sql.Literal, labels)),
            )
        for table in self.structure.tables:
            rule = self.rules.tables.get(table)
            self._copy(table, rule)
            if rule is not None and rule.duplicate:
                self._duplicate(table, rule)
            if rule is not None and rule.shift:
                self._shift(table, rule)
        # The columns need the variant's own enum, or `rating = 'PG'::mpaa_rating` would compare
        # two different types. A domain over the base enum fails the same way.
        for table, column, enum in self.structure.enum_columns:
            self._run(
                "alter table {0} alter column {1} type {2} using {1}::text::{2}",
                self._new(table),
                sql.Identifier(column),
                self._new(enum),
            )
        # The base schema comes second because some views call functions that only exist there.
        self._run("set local search_path = {}, {}", schema, sql.Identifier(BASE_SCHEMA))
        for key in self.structure.foreign_keys:
            self._run(
                "alter table {} add foreign key ({}) references {} ({})",
                self._new(key.table),
                _names(key.columns),
                self._new(key.parent),
                _names(key.parent_columns),
            )
        for view, definition in self.structure.views:
            self._run("create view {} as {}", self._new(view), sql.SQL(definition))
        for table in self.structure.tables:
            self._run("analyze {}", self._new(table))
        reader = sql.Identifier(USERS["read"])
        self._run("grant usage on schema {} to {}", schema, reader)
        self._run("grant select on all tables in schema {} to {}", schema, reader)

    def _copy(self, table: str, rule: TableRule | None) -> None:
        """Copy the rows that survive the draw and whose parents survived it."""
        self._run(
            "create table {} (like {} including constraints including indexes)",
            self._new(table),
            _base(table),
        )
        conditions: list[sql.Composable] = [
            self._parent_exists(key) for key in self.structure.foreign_keys if key.table == table
        ]
        if rule is not None and rule.delete:
            conditions.append(
                sql.SQL("(({}) or {} >= {})").format(
                    sql.SQL(rule.keep),
                    self._draw("delete", table, rule.key),
                    sql.Literal(rule.delete),
                )
            )
        # `keep` conditions name base tables without a schema.
        self._run("set local search_path = {}", sql.Identifier(BASE_SCHEMA))
        self._run(
            "insert into {} select * from {} as source where {}",
            self._new(table),
            _base(table),
            sql.SQL(" and ").join(conditions) if conditions else sql.SQL("true"),
        )

    def _parent_exists(self, key: _ForeignKey) -> sql.Composable:
        pairs = zip(key.parent_columns, key.columns, strict=True)
        return sql.SQL("({} or exists (select from {} as parent where {}))").format(
            sql.SQL(" or ").join(
                sql.SQL("source.{} is null").format(sql.Identifier(name)) for name in key.columns
            ),
            self._new(key.parent),
            sql.SQL(" and ").join(
                sql.SQL("parent.{} = source.{}").format(
                    sql.Identifier(theirs), sql.Identifier(ours)
                )
                for theirs, ours in pairs
            ),
        )

    def _duplicate(self, table: str, rule: TableRule) -> None:
        """Add copies with new ids: a second payment for one rental, another copy of a film.

        Dates in a copy are an hour earlier. `rental` allows no two rows with the same date, copy
        and customer, and whole-day shifts could otherwise put a row and its copy on one date.
        """
        (key,) = rule.key
        columns = [
            row[0]
            for row in self.admin.execute(
                "select attname from pg_attribute where attrelid = format('%%I.%%I', %s::text,"
                " %s::text)::regclass and attnum > 0 and not attisdropped order by attnum",
                [self.name, table],
            )
        ]
        values: dict[str, sql.Composable] = {column: sql.Identifier(column) for column in columns}
        values[key] = sql.SQL("{0} + (select max({0}) from {1})").format(
            sql.Identifier(key), _base(table)
        )
        for column in rule.shift:
            values[column] = sql.SQL("{} - interval '1 hour'").format(sql.Identifier(column))
        self._run(
            "insert into {0} ({1}) select {2} from {0} where {3} < {4}",
            self._new(table),
            _names(columns),
            sql.SQL(", ").join(values.values()),
            self._draw("duplicate", table, rule.key),
            sql.Literal(rule.duplicate),
        )

    def _shift(self, table: str, rule: TableRule) -> None:
        """Move each row by whole days, the same for all its dates, but never past `as_of`."""
        span = 2 * self.rules.shift_days + 1
        days = sql.SQL("((floor({} * {})::int - {}) * interval '1 day')").format(
            self._draw("shift", table, rule.key),
            sql.Literal(span),
            sql.Literal(self.rules.shift_days),
        )
        self._run(
            "update {} set {} where {} + {} < {}::date",
            self._new(table),
            sql.SQL(", ").join(
                sql.SQL("{0} = {0} + {1}").format(sql.Identifier(column), days)
                for column in rule.shift
            ),
            sql.Identifier(rule.shift[0]),
            days,
            sql.Literal(self.as_of.isoformat()),
        )

    def _draw(self, purpose: str, table: str, key: Sequence[str]) -> sql.Composable:
        """Return SQL for a number in [0, 1) that depends on nothing but the seed and the row.

        random() would give different rows whenever Postgres reads the table in another order.
        """
        return sql.SQL(
            "(('x' || left(md5(concat_ws(':', {}, {})), 8))::bit(32)::bigint / {})"
        ).format(
            sql.Literal(f"{self.seed}:{purpose}:{table}"),
            _names(key),
            sql.Literal(2.0**32),
        )

    def _new(self, name: str) -> sql.Identifier:
        return sql.Identifier(self.name, name)

    def _run(self, template: str, *parts: sql.Composable) -> None:
        self.admin.execute(sql.SQL(template).format(*parts))


def _read_structure(admin: psycopg.Connection) -> _Structure:
    """Read what to copy. Partitions are left out; the variants hold one plain table instead."""
    admin.execute(
        sql.SQL("set local search_path = {}").format(sql.Identifier(BASE_SCHEMA))
    )  # so the view definitions come out without schema names
    tables = admin.execute(
        "select relname from pg_class where relnamespace = %s::regnamespace"
        " and relkind in ('r', 'p') and not relispartition order by relname",
        [BASE_SCHEMA],
    ).fetchall()
    # Pagila declares the keys of `payment` on its partitions, so look them up for the parent.
    keys = admin.execute(
        """
        select distinct child.relname, parent.relname,
               (select array_agg(a.attname::text order by k.position)
                from unnest(c.conkey) with ordinality k(number, position)
                join pg_attribute a on a.attrelid = c.conrelid and a.attnum = k.number),
               (select array_agg(a.attname::text order by k.position)
                from unnest(c.confkey) with ordinality k(number, position)
                join pg_attribute a on a.attrelid = c.confrelid and a.attnum = k.number)
        from pg_constraint c
        left join pg_inherits i on i.inhrelid = c.conrelid
        join pg_class child on child.oid = coalesce(i.inhparent, c.conrelid)
        join pg_class parent on parent.oid = c.confrelid
        where c.contype = 'f' and c.connamespace = %s::regnamespace
        order by 1, 2, 3
        """,
        [BASE_SCHEMA],
    ).fetchall()
    domains = admin.execute(
        "select typname from pg_type where typnamespace = %s::regnamespace and typtype = 'd'"
        " order by typname",
        [BASE_SCHEMA],
    ).fetchall()
    enums = admin.execute(
        "select t.typname, array_agg(e.enumlabel::text order by e.enumsortorder)"
        " from pg_type t join pg_enum e on e.enumtypid = t.oid"
        " where t.typnamespace = %s::regnamespace group by t.typname order by t.typname",
        [BASE_SCHEMA],
    ).fetchall()
    enum_columns = admin.execute(
        "select c.relname, a.attname, t.typname from pg_attribute a"
        " join pg_class c on c.oid = a.attrelid join pg_type t on t.oid = a.atttypid"
        " where c.relnamespace = %s::regnamespace and c.relkind in ('r', 'p')"
        " and not c.relispartition and not a.attisdropped and t.typtype = 'e' order by 1, 2",
        [BASE_SCHEMA],
    ).fetchall()
    # Not materialized views: Pagila's only one has never been filled, so nothing can query it.
    views = admin.execute(
        "select relname, pg_get_viewdef(oid) from pg_class"
        " where relnamespace = %s::regnamespace and relkind = 'v' order by oid",
        [BASE_SCHEMA],
    ).fetchall()
    foreign_keys = tuple(
        _ForeignKey(table, tuple(columns), parent, tuple(parent_columns))
        for table, parent, columns, parent_columns in keys
    )
    order: TopologicalSorter[str] = TopologicalSorter({name: () for (name,) in tables})
    for key in foreign_keys:
        order.add(key.table, key.parent)
    return _Structure(
        tables=tuple(order.static_order()),
        foreign_keys=foreign_keys,
        domains=tuple(name for (name,) in domains),
        enums=tuple((name, tuple(labels)) for name, labels in enums),
        enum_columns=tuple(enum_columns),
        views=tuple(views),
    )


def _base(name: str) -> sql.Identifier:
    return sql.Identifier(BASE_SCHEMA, name)


def _names(columns: Sequence[str]) -> sql.Composed:
    return sql.SQL(", ").join(map(sql.Identifier, columns))
