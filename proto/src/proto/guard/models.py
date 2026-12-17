"""What goes into the guard and what comes out."""

from collections.abc import Mapping
from dataclasses import InitVar, dataclass, field
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:  # fanout.py imports this module
    from proto.guard.fanout import KeyFacts

Dialect = Literal["postgres", "mysql"]

GUARD_TOKEN = object()  # only sql_guard.py may use this


class TableRef(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_: str = Field(alias="schema")
    name: str

    def __str__(self) -> str:
        return f"{self.schema_}.{self.name}"


@dataclass(frozen=True)
class GuardContext:
    """The schema a statement is checked against, and what the caller may do with it.

    `tables` maps every known table to its columns and their types. `allowed_tables` narrows that
    for one caller; None means all of them. Unqualified names resolve to `default_schema`, so the
    connection that runs the statement must use the same search_path. On MySQL a schema is a
    database, and `default_schema` is the one the connection uses, such as "sakila".

    `primary_keys` is needed for writes only: a table without an entry can't be written to.
    Without `key_facts` the fan-out check is skipped.
    """

    tables: Mapping[TableRef, Mapping[str, str]]
    allowed_tables: frozenset[TableRef] | None = None
    mode: Literal["read_only", "read_write"] = "read_only"
    default_schema: str = "public"
    row_cap: int = 1_000
    primary_keys: Mapping[TableRef, tuple[str, ...]] = field(default_factory=dict)
    key_facts: "KeyFacts | None" = None
    dialect: Dialect = "postgres"

    def permits(self, table: TableRef) -> bool:
        return table in self.tables and (
            self.allowed_tables is None or table in self.allowed_tables
        )


@dataclass(frozen=True)
class GuardedSQL:
    """SQL that passed the guard. Only the guard can make one, and dataclasses.replace() fails."""

    sql: str
    kind: Literal["read", "write"]
    tables: frozenset[TableRef]
    default_schema: str  # what unqualified names were resolved to; the executor sets search_path
    guard_version: str
    token: InitVar[object]
    dialect: Dialect = "postgres"  # the executor refuses a connection of another kind

    def __post_init__(self, token: object) -> None:
        if token is not GUARD_TOKEN:
            raise TypeError("GuardedSQL can only be created by the guard")


@dataclass(frozen=True)
class GuardDecision:
    """The verdict. If `ok` is False, `rule` is the check that failed and `reasons` says why."""

    ok: bool
    guarded: GuardedSQL | None = None
    rule: str | None = None
    reasons: tuple[str, ...] = ()


class Rejected(Exception):
    """Raised inside the guard to stop at the first failed rule. Never leaves check()."""

    def __init__(self, rule: str, reason: str) -> None:
        super().__init__(reason)
        self.rule = rule
        self.reason = reason
