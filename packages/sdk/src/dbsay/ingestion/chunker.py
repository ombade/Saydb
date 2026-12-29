"""The text that gets embedded and searched for each table (LLD 8.6)."""

from collections.abc import Iterable, Mapping

from dbsay.models import Chunk, ColumnRecord, Relationship, TableRecord

WIDE_TABLE_COLUMNS = 40
SHORT_TYPES = {
    "integer": "int",
    "character varying": "varchar",
    "timestamp with time zone": "timestamp",
    "timestamp without time zone": "timestamp",
}


def chunk_table(
    table: TableRecord,
    relationships: Iterable[Relationship],
    wide_table_columns: int = WIDE_TABLE_COLUMNS,
) -> list[Chunk]:
    """Return one chunk for the table, and one per column if the table is wide.

    `relationships` may hold those of other tables too.
    """
    links = {
        link.source_columns[0]: link.target.name
        for link in relationships
        if link.source == table.ref
        and len(link.source_columns) == 1
        and link.confirmed is not False
        and link.kind != "embedded"
    }
    name = str(table.ref)
    chunks = [Chunk(id=f"table:{name}", kind="table", ref=name, text=_table_text(table, links))]
    if len(table.columns) > wide_table_columns:
        chunks += [
            Chunk(
                id=f"column:{name}.{column.name}",
                kind="column",
                ref=name,
                text=_column_text(table, column),
            )
            for column in table.columns
        ]
    return chunks


def _table_text(table: TableRecord, links: Mapping[str, str]) -> str:
    grain = f" ({table.grain})" if table.grain else ""
    about = table.description or table.comment
    values = [
        f"{column.name}: {', '.join(column.distinct_values)}"
        for column in table.columns
        if column.distinct_values
    ]
    lines = [
        f"Table: {table.ref}{grain}",
        f"Description: {about}" if about else "",
        f"Columns: {', '.join(_column(table, column, links) for column in table.columns)}",
        f"Values: {'; '.join(values)}" if values else "",
        f"Terms: {', '.join(table.terms)}" if table.terms else "",
    ]
    return "\n".join(line for line in lines if line)


def _column(table: TableRecord, column: ColumnRecord, links: Mapping[str, str]) -> str:
    details = SHORT_TYPES.get(column.data_type, column.data_type)
    if column.name in table.primary_key:
        details += ", pk"
    if column.name in links:
        details += f" -> {links[column.name]}"
    return f"{column.name} ({details})"


def _column_text(table: TableRecord, column: ColumnRecord) -> str:
    text = f"Column {table.ref}.{column.name} ({column.data_type}) in table {table.ref.name}"
    if column.comment:
        text += f": {column.comment}"
    if column.distinct_values:
        text += f": values {', '.join(column.distinct_values)}"
    return text
