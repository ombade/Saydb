"""Read tables, columns, keys, indexes and comments from the Postgres catalog, in batches.

These are fixed catalog queries written here, with values passed as parameters. They don't go
through the guard, which blocks the system catalogs. Only what the credential may read is
returned: a table it can't select from would only lead to queries that fail.
"""

from collections import defaultdict
from collections.abc import Iterator
from typing import Any, Literal

import psycopg

from dbsay.models import ForeignKey, IndexRecord, RawColumn, RawTable, TableRef

BATCH = 100

PG_TABLES = """
select c.oid, n.nspname, c.relname, c.relkind::text, obj_description(c.oid, 'pg_class'),
       case when c.reltuples >= 0 then c.reltuples::bigint end
from pg_catalog.pg_class c join pg_catalog.pg_namespace n on n.oid = c.relnamespace
where c.relkind in ('r', 'p', 'v', 'm', 'f')
  and not c.relispartition
  and c.relispopulated  -- an unpopulated materialized view can't be queried
  and n.nspname not like 'pg\\_%%' and n.nspname <> 'information_schema'
  and (%(schemas)s::text[] is null or n.nspname = any(%(schemas)s))
  and has_schema_privilege(n.oid, 'USAGE')
  and has_any_column_privilege(c.oid, 'SELECT')
order by n.nspname, c.relname
"""

PG_COLUMNS = """
select a.attrelid, a.attname, format_type(a.atttypid, a.atttypmod), not a.attnotnull,
       pg_get_expr(d.adbin, d.adrelid), col_description(a.attrelid, a.attnum)
from pg_catalog.pg_attribute a
left join pg_catalog.pg_attrdef d on d.adrelid = a.attrelid and d.adnum = a.attnum
where a.attrelid = any(%s) and a.attnum > 0 and not a.attisdropped
  and has_column_privilege(a.attrelid, a.attnum, 'SELECT')
order by a.attrelid, a.attnum
"""

PG_INDEXES = """
select i.indrelid, c.relname, i.indisprimary,
       i.indisunique and i.indpred is null and i.indexprs is null,
       array(select a.attname::text
             from unnest(i.indkey::int2[]) with ordinality as k(attnum, position)
             join pg_catalog.pg_attribute a on a.attrelid = i.indrelid and a.attnum = k.attnum
             where k.position <= i.indnkeyatts
             order by k.position)
from pg_catalog.pg_index i join pg_catalog.pg_class c on c.oid = i.indexrelid
where i.indrelid = any(%s) and i.indisvalid
order by i.indrelid, c.relname
"""

# Foreign keys may be declared on the partitions and not on the partitioned table, as Pagila does
# for payment. Queries use the partitioned table, so its partitions' keys count as its own.
PG_FOREIGN_KEYS = """
select distinct owner.oid, tn.nspname, tc.relname,
       array(select a.attname::text from unnest(f.conkey) with ordinality as k(attnum, position)
             join pg_catalog.pg_attribute a on a.attrelid = f.conrelid and a.attnum = k.attnum
             order by k.position) as columns,
       array(select a.attname::text from unnest(f.confkey) with ordinality as k(attnum, position)
             join pg_catalog.pg_attribute a on a.attrelid = f.confrelid and a.attnum = k.attnum
             order by k.position) as target_columns
from pg_catalog.pg_constraint f
join pg_catalog.pg_class s on s.oid = f.conrelid
cross join lateral (
  select case when s.relispartition then pg_partition_root(s.oid)::oid else s.oid end as oid
) as owner
join pg_catalog.pg_class tc on tc.oid = f.confrelid
join pg_catalog.pg_namespace tn on tn.oid = tc.relnamespace
where f.contype = 'f' and owner.oid = any(%s) and not tc.relispartition
order by owner.oid, columns, tn.nspname, tc.relname
"""

PG_KINDS: dict[str, Literal["table", "view", "materialized_view"]] = {
    "r": "table",
    "p": "table",
    "f": "table",
    "v": "view",
    "m": "materialized_view",
}


def introspect_postgres(
    connection: psycopg.Connection, schemas: list[str] | None = None
) -> Iterator[RawTable]:
    """Yield every readable table and view, ordered by name. Partitions are left out."""
    tables = connection.execute(PG_TABLES, {"schemas": schemas}).fetchall()
    for start in range(0, len(tables), BATCH):
        batch = tables[start : start + BATCH]
        oids = [row[0] for row in batch]
        columns = _by_first(connection.execute(PG_COLUMNS, [oids]).fetchall())
        indexes = _by_first(connection.execute(PG_INDEXES, [oids]).fetchall())
        foreign_keys = _by_first(connection.execute(PG_FOREIGN_KEYS, [oids]).fetchall())
        for oid, schema, name, kind, comment, row_estimate in batch:
            yield RawTable(
                ref=TableRef(schema=schema, name=name),
                kind=PG_KINDS[kind],
                comment=comment,
                row_estimate=row_estimate,
                columns=tuple(
                    RawColumn(
                        name=column,
                        data_type=type_,
                        nullable=nullable,
                        default=default,
                        comment=note,
                    )
                    for column, type_, nullable, default, note in columns[oid]
                ),
                primary_key=next(
                    (tuple(key) for _, primary, _, key in indexes[oid] if primary), ()
                ),
                indexes=tuple(
                    IndexRecord(name=index, columns=tuple(key), unique=unique)
                    for index, _, unique, key in indexes[oid]
                ),
                foreign_keys=tuple(
                    ForeignKey(
                        columns=tuple(source),
                        target=TableRef(schema=target_schema, name=target),
                        target_columns=tuple(target_columns),
                    )
                    for target_schema, target, source, target_columns in foreign_keys[oid]
                ),
            )


def _by_first(rows: list[tuple[Any, ...]]) -> defaultdict[Any, list[tuple[Any, ...]]]:
    """Group rows by their first value and drop it from them."""
    groups: defaultdict[Any, list[tuple[Any, ...]]] = defaultdict(list)
    for first, *rest in rows:
        groups[first].append(tuple(rest))
    return groups
