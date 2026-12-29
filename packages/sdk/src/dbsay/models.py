"""Tables, columns and links, as the database describes them and as dbsay stores them (LLD 7)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SqlDialect = Literal["postgres", "mysql"]
Dialect = Literal["postgres", "mysql", "mongodb"]
Pii = Literal["none", "likely", "confirmed"]
# On MongoDB a schema is a database, a table a collection, and a column a path like `items[].sku`.
TableKind = Literal["table", "view", "materialized_view", "collection", "timeseries"]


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
    presence: float | None = None  # MongoDB: the share of sampled documents that have the field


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
    kind: TableKind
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

    On MongoDB also "embedded": a sub-document or an array inside its own collection, which needs
    no join. Source and target are the same.

    `confirmed` is the user's decision on an inferred one: None until they make it.
    """

    source: TableRef
    source_columns: tuple[str, ...]
    target: TableRef
    target_columns: tuple[str, ...]
    kind: Literal["declared", "inferred", "embedded"]
    confidence: float = Field(default=1.0, ge=0, le=1)
    confirmed: bool | None = None
    cardinality: Literal["many_to_one", "one_to_one", "one_to_many"] = "many_to_one"


class ColumnRecord(Frozen):
    """A column as the rest of the pipeline sees it. Personal columns never carry values."""

    name: str
    data_type: str
    nullable: bool
    default: str | None = None
    comment: str | None = None
    presence: float | None = None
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
    kind: TableKind
    columns: tuple[ColumnRecord, ...]
    primary_key: tuple[str, ...] = ()
    comment: str | None = None
    row_estimate: int | None = None
    struct_hash: str
    description: str | None = None
    grain: str | None = None
    terms: tuple[str, ...] = ()
    description_source: Literal["llm", "user", "none"] = "none"
    foreign_keys: tuple[ForeignKey, ...] = ()
    indexes: tuple[IndexRecord, ...] = ()

    @property
    def raw(self) -> RawTable:
        """The table as the database described it."""
        return RawTable(
            ref=self.ref,
            kind=self.kind,
            columns=tuple(
                RawColumn(
                    name=column.name,
                    data_type=column.data_type,
                    nullable=column.nullable,
                    default=column.default,
                    comment=column.comment,
                    presence=column.presence,
                )
                for column in self.columns
            ),
            primary_key=self.primary_key,
            foreign_keys=self.foreign_keys,
            indexes=self.indexes,
            comment=self.comment,
            row_estimate=self.row_estimate,
        )


class Chunk(Frozen):
    """A piece of text to search. `ref` is the table's full name, or the id of a term or query."""

    id: str
    kind: Literal["table", "column", "glossary", "verified_query", "pattern"]
    ref: str
    text: str


class ScoredChunk(Frozen):
    """Higher scores are better, but vector and keyword scores can't be compared."""

    chunk: Chunk
    score: float


class GlossaryTerm(Frozen):
    """`sql_hint` is an example condition, like `last_login_at >= now() - interval '30 days'`."""

    term: str
    synonyms: tuple[str, ...] = ()
    definition: str
    sql_hint: str | None = None
    last_confirmed_at: datetime | None = None


class VerifiedQuery(Frozen):
    """A question with SQL that somebody checked."""

    id: str
    question: str
    sql: str
    tables: tuple[TableRef, ...] = ()
    source: Literal["seed", "user_feedback", "eval"] = "seed"
    last_confirmed_at: datetime | None = None


class Turn(Frozen):
    """An earlier question and its SQL, which is empty if it was about the tables themselves.
    Result rows are never kept for the model."""

    question: str
    sql: str
