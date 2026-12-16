"""A table as the database describes it, before anything is generated or inferred."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from proto.guard.models import TableRef

Dialect = Literal["postgres", "mysql"]
Pii = Literal["none", "likely", "confirmed"]


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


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
