"""Read tables, columns, keys, indexes and comments from MySQL's information_schema, in batches.

These are fixed queries with values passed as parameters, like the ones in introspect_pg.py.
"""

from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from dbsay.adapters.sql.introspect_pg import BATCH, _by_first
from dbsay.models import ForeignKey, IndexRecord, RawColumn, RawTable, TableRef

if TYPE_CHECKING:
    import pymysql

MYSQL_SYSTEM_SCHEMAS = ("mysql", "information_schema", "performance_schema", "sys")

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
    connection: "pymysql.Connection", schemas: list[str] | None = None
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
