"""Read tables, columns, keys, indexes and comments from the catalog, a batch at a time.

These are fixed catalog queries written here, with values passed as parameters. They don't go
through the guard, which blocks the system catalogs. Only what the credential may read is
returned: a table it can't select from would only lead to queries that fail.
"""

from collections import defaultdict
from collections.abc import Iterator
from typing import Any, Literal

import psycopg
import pymysql

from proto.guard.models import TableRef
from proto.ingest.models import ForeignKey, IndexRecord, RawColumn, RawTable

BATCH = 100
MYSQL_SYSTEM_SCHEMAS = ("mysql", "information_schema", "performance_schema", "sys")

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


# MySQL 8 shows only what the credential can access in information_schema. The aliases matter:
# without them the column names come back in upper case.
MYSQL_TABLES = """
select table_schema, table_name, table_type, table_comment, table_rows
from information_schema.tables
where table_schema in %s
order by table_schema, table_name
"""

MYSQL_COLUMNS = """
select table_name, column_name, column_type, is_nullable = 'YES', column_default, extra,
       column_comment
from information_schema.columns
where table_schema = %s and table_name in %s
order by table_name, ordinal_position
"""

# column_name is null for an expression; sub_part is set when only a prefix is indexed.
MYSQL_INDEXES = """
select table_name, index_name, non_unique, column_name, sub_part
from information_schema.statistics
where table_schema = %s and table_name in %s
order by table_name, index_name, seq_in_index
"""

MYSQL_FOREIGN_KEYS = """
select table_name, constraint_name, column_name, referenced_table_schema, referenced_table_name,
       referenced_column_name
from information_schema.key_column_usage
where table_schema = %s and table_name in %s and referenced_table_name is not null
order by table_name, constraint_name, ordinal_position
"""


def introspect_mysql(
    connection: pymysql.Connection, schemas: list[str] | None = None
) -> Iterator[RawTable]:
    """Yield every readable table and view, ordered by name."""
    with connection.cursor() as cursor:
        if schemas is None:
            cursor.execute("show databases")
            schemas = [name for (name,) in cursor.fetchall() if name not in MYSQL_SYSTEM_SCHEMAS]
        if not schemas:
            return
        cursor.execute(MYSQL_TABLES, [schemas])
        by_schema = _by_first(list(cursor.fetchall()))
        for schema, tables in by_schema.items():
            for start in range(0, len(tables), BATCH):
                batch = tables[start : start + BATCH]
                arguments = [schema, [row[0] for row in batch]]
                cursor.execute(MYSQL_COLUMNS, arguments)
                columns = _by_first(list(cursor.fetchall()))
                cursor.execute(MYSQL_INDEXES, arguments)
                indexes = _by_first(list(cursor.fetchall()))
                cursor.execute(MYSQL_FOREIGN_KEYS, arguments)
                foreign_keys = _by_first(list(cursor.fetchall()))
                for name, *details in batch:
                    yield _mysql_table(
                        TableRef(schema=schema, name=name),
                        details,
                        columns[name],
                        indexes[name],
                        foreign_keys[name],
                    )


def _mysql_table(
    ref: TableRef,
    details: list[Any],
    columns: list[tuple[Any, ...]],
    index_rows: list[tuple[Any, ...]],
    key_rows: list[tuple[Any, ...]],
) -> RawTable:
    table_type, comment, row_estimate = details
    is_view = "VIEW" in table_type
    indexes = []
    primary_key: tuple[str, ...] = ()
    for index, parts in _by_first(index_rows).items():
        names = tuple(column for _, column, _ in parts if column is not None)
        whole_columns = all(column is not None and prefix is None for _, column, prefix in parts)
        indexes.append(
            IndexRecord(name=index, columns=names, unique=whole_columns and not parts[0][0])
        )
        if index == "PRIMARY":
            primary_key = names
    return RawTable(
        ref=ref,
        kind="view" if is_view else "table",
        comment=None if is_view else comment or None,  # a view's comment is the word VIEW
        row_estimate=row_estimate,
        columns=tuple(
            RawColumn(
                name=column,
                data_type=type_,
                nullable=bool(nullable),
                default=" ".join(filter(None, (default, extra))) or None,
                comment=note or None,
            )
            for column, type_, nullable, default, extra, note in columns
        ),
        primary_key=primary_key,
        indexes=tuple(indexes),
        foreign_keys=tuple(
            ForeignKey(
                columns=tuple(part[0] for part in parts),
                target=TableRef(schema=parts[0][1], name=parts[0][2]),
                target_columns=tuple(part[3] for part in parts),
            )
            for parts in _by_first(key_rows).values()
        ),
    )
