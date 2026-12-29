"""lookup_schema: everything known about the tables the model names."""

import difflib
import json
from collections.abc import Iterator, Mapping
from typing import Protocol

from pydantic import BaseModel, Field
from sqlglot import exp

from dbsay.guard import GuardContext
from dbsay.models import ColumnProfile, Dialect, Frozen, RawColumn, RawTable, Relationship, TableRef
from dbsay.security.untrusted import one_line, wrap_untrusted
from dbsay.tools.base import Tool, echo

MAX_TABLES = 5
MAX_SUGGESTIONS = 3
MAX_COMMENT = 300
MAX_DESCRIPTION = 600


class TableDetails(Frozen):
    """A table with everything ingestion found out about it.

    `inferred` holds relationships that start at this table and aren't declared as foreign keys.
    A column without a profile is shown without values.
    """

    table: RawTable
    description: str | None = None
    profiles: Mapping[str, ColumnProfile] = Field(default_factory=dict)
    inferred: tuple[Relationship, ...] = ()


class SchemaCatalog(Protocol):
    def table_details(self, table: TableRef) -> TableDetails | None:
        """Return what is stored about a table, or None. The caller has checked permission."""
        ...


class SchemaArguments(BaseModel):
    tables: list[str] = Field(
        min_length=1, max_length=MAX_TABLES, description='Table names, like "public.rental"'
    )


def lookup_schema(context: GuardContext, catalog: SchemaCatalog) -> Tool[SchemaArguments]:
    """`context` decides which tables exist for this caller; the catalog only adds the details."""
    permitted = sorted(filter(context.permits, context.tables), key=str)

    def answer(arguments: SchemaArguments) -> str:
        return "\n\n".join(_look_up(name) for name in dict.fromkeys(arguments.tables))

    def _look_up(name: str) -> str:
        table = _resolve(name, permitted, context.default_schema)
        details = catalog.table_details(table) if table else None
        if details is None:
            return _unknown(name, permitted)
        return wrap_untrusted(describe_table(details, context))

    return Tool(
        name="lookup_schema",
        description=(
            "Columns, types, keys, relationships and known values of up to"
            f" {MAX_TABLES} tables. Use it for a table that isn't described yet."
        ),
        arguments=SchemaArguments,
        answer=answer,
    )


def _resolve(name: str, permitted: list[TableRef], default_schema: str) -> TableRef | None:
    """Find a table by full or plain name, without regard to case if nothing matches exactly."""
    plain = name.strip().replace('"', "").replace("`", "")
    for fold in (str, str.casefold):
        wanted = fold(plain)
        for table in permitted:
            if wanted == fold(str(table)):
                return table
        same_name = [table for table in permitted if wanted == fold(table.name)]
        for table in same_name:
            if table.schema_ == default_schema:
                return table
        if len(same_name) == 1:
            return same_name[0]
    return None


def _unknown(name: str, permitted: list[TableRef]) -> str:
    """The guard's message. It is the same for a missing and a forbidden table."""
    message = f"unknown table, or not permitted: {echo(name)}"
    names = {str(table).casefold(): table for table in permitted}
    names |= {table.name.casefold(): table for table in permitted}
    wanted = name.strip().casefold()
    close = difflib.get_close_matches(wanted, names, n=2 * MAX_SUGGESTIONS, cutoff=0.6)
    similar = list(dict.fromkeys(str(names[match]) for match in close))[:MAX_SUGGESTIONS]
    if not similar:
        return message
    return f"{message}. Tables with a similar name:\n{wrap_untrusted(', '.join(similar))}"


def describe_table(details: TableDetails, context: GuardContext) -> str:
    """Write a table out as text, without the untrusted wrapper.

    Leaves out relationships to tables the caller may not see, and the values of personal columns.
    """
    table = details.table
    links = list(visible_links(details, context))
    return "\n".join(
        [
            _with_comment(f"{table.kind.replace('_', ' ')} {table.ref}", table.comment),
            *_facts(details),
            "columns:",
            *(f"  {_column(column, details, context.dialect, links)}" for column in table.columns),
            *(
                f"({', '.join(link.source_columns)}) {_target(link)}"
                for link in links
                if len(link.source_columns) > 1
            ),
        ]
    )


def _facts(details: TableDetails) -> Iterator[str]:
    table = details.table
    if details.description:
        yield f"description: {one_line(details.description, MAX_DESCRIPTION)}"
    if table.row_estimate is not None and table.row_estimate >= 0:
        yield f"rows: about {table.row_estimate:,}"
    if table.primary_key:
        yield f"primary key: {', '.join(table.primary_key)}"
    unique = dict.fromkeys(index.columns for index in table.indexes if index.unique)
    for columns in unique:
        if columns and columns != table.primary_key:
            yield f"unique: {', '.join(columns)}"


def visible_links(details: TableDetails, context: GuardContext) -> Iterator[Relationship]:
    """Links that start at this table, without rejected ones and ones to a hidden table."""
    table = details.table
    for key in table.foreign_keys:
        if context.permits(key.target):
            yield Relationship(
                source=table.ref,
                source_columns=key.columns,
                target=key.target,
                target_columns=key.target_columns,
                kind="declared",
            )
    for link in details.inferred:
        if link.confirmed is not False and context.permits(link.target):
            yield link


def _column(
    column: RawColumn, details: TableDetails, dialect: Dialect, links: list[Relationship]
) -> str:
    parts = [f"{column.name} {column.data_type}"]
    if not column.nullable:
        parts.append("not null")
    if column.presence is not None and column.presence < 1:
        parts.append(f"in {_share(column.presence)} of documents")
    parts += [_target(link) for link in links if link.source_columns == (column.name,)]
    profile = details.profiles.get(column.name)
    if profile is not None and profile.pii != "none":
        parts.append("personal data, values not shown")
    elif profile is not None and profile.distinct is not None:
        label = "values" if profile.distinct.complete else "some of the values"
        literals = (_literal(value, dialect) for value in profile.distinct.values)
        parts.append(f"{label}: {', '.join(literals)}")
    return _with_comment(", ".join(parts), column.comment)


def _literal(value: str, dialect: Dialect) -> str:
    """The value as a query would write it. MongoDB pipelines are JSON."""
    if dialect == "mongodb":
        return json.dumps(value, ensure_ascii=False)
    return exp.Literal.string(value).sql(dialect)


def _share(presence: float) -> str:
    return "under 1%" if presence < 0.01 else f"{min(round(presence * 100), 99)}%"


def _target(link: Relationship) -> str:
    guess = " (inferred, not declared)" if link.kind == "inferred" and not link.confirmed else ""
    return f"references {link.target}({', '.join(link.target_columns)}){guess}"


def _with_comment(text: str, comment: str | None) -> str:
    return f"{text} -- {one_line(comment, MAX_COMMENT)}" if comment else text
