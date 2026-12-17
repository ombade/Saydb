"""Tables, columns and links, as the database describes them and as dbsay stores them (LLD 7)."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Dialect = Literal["postgres", "mysql"]
Pii = Literal["none", "likely", "confirmed"]


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class TableRef(Frozen):
    schema_: str = Field(alias="schema")
    name: str

    def __str__(self) -> str:
        return f"{self.schema_}.{self.name}"


class RawColumn(Frozen):
    name: str
    data_type: str
    nullable: bool
    default: str | None = None
    comment: str | None = None


class ForeignKey(Frozen):
    columns: tuple[str, ...]
    target: TableRef
    target_columns: tuple[str, ...]


class IndexRecord(Frozen):
    """`unique` is False for a unique index that covers only some rows or an expression."""

    name: str
    columns: tuple[str, ...]
    unique: bool


class RawTable(Frozen):
    ref: TableRef
    kind: Literal["table", "view", "materialized_view"]
    columns: tuple[RawColumn, ...]  # in table order
    primary_key: tuple[str, ...] = ()
    foreign_keys: tuple[ForeignKey, ...] = ()
    indexes: tuple[IndexRecord, ...] = ()
    comment: str | None = None
    row_estimate: int | None = None

    def is_unique(self, column: str) -> bool:
        return self.primary_key == (column,) or any(
            index.unique and index.columns == (column,) for index in self.indexes
        )

    def has_key_within(self, columns: tuple[str, ...]) -> bool:
        """True when a primary or unique key uses only these columns, so they never repeat."""
        keys = [self.primary_key, *(index.columns for index in self.indexes if index.unique)]
        return any(key and set(key) <= set(columns) for key in keys)


class Relationship(Frozen):
    """A foreign key, declared in the database or inferred from names and values.

    `confirmed` is the user's decision on an inferred one: None until they make it.
    """

    source: TableRef
    source_columns: tuple[str, ...]
    target: TableRef
    target_columns: tuple[str, ...]
    kind: Literal["declared", "inferred"]
    confidence: float = Field(default=1.0, ge=0, le=1)
    confirmed: bool | None = None
    cardinality: Literal["many_to_one", "one_to_one"] = "many_to_one"


class ColumnRecord(Frozen):
    """A column as the rest of the pipeline sees it. Personal columns never carry values."""

    name: str
    data_type: str
    nullable: bool
    comment: str | None = None
    pii: Pii = "none"
    distinct_values: tuple[str, ...] | None = Field(default=None, repr=False)
    values_complete: bool = False


class DistinctValues(Frozen):
    """`complete` is False if only part of the table was read, so other values may exist."""

    values: tuple[str, ...] = Field(repr=False)
    complete: bool


class ColumnProfile(Frozen):
    pii: Pii = "none"
    distinct: DistinctValues | None = None


class TableRecord(Frozen):
    ref: TableRef
    kind: Literal["table", "view", "materialized_view"]
    columns: tuple[ColumnRecord, ...]
    primary_key: tuple[str, ...] = ()
    comment: str | None = None
    row_estimate: int | None = None
    struct_hash: str
    description: str | None = None
    grain: str | None = None
    terms: tuple[str, ...] = ()
    description_source: Literal["llm", "user", "none"] = "none"


class Chunk(Frozen):
    """A piece of text to search. `ref` is the table's full name, or the id of a term or query."""

    id: str
    kind: Literal["table", "column", "glossary", "verified_query", "pattern"]
    ref: str
    text: str
