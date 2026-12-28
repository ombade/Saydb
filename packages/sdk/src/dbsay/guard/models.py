"""What goes into the guard and what comes out."""

from collections.abc import Mapping
from dataclasses import InitVar, dataclass, field
from typing import TYPE_CHECKING, Literal

from dbsay.models import Dialect, TableRef

if TYPE_CHECKING:  # fanout.py imports this module
    from dbsay.guard.fanout import KeyFacts

GUARD_TOKEN = object()  # only sql_guard.py and mongo_guard.py may use this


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
class GuardedQuery:
    """A query that passed the guard. Only the guard makes them; dataclasses.replace() fails.

    For MongoDB `sql` holds JSON: `{"collection": "orders", "pipeline": [...]}`, or a change with
    `update_many`, `delete_many` or `insert_many` in place of the pipeline.
    """

    sql: str
    kind: Literal["read", "write"]
    tables: frozenset[TableRef]
    default_schema: str  # what unqualified names were resolved to; the executor sets search_path
    guard_version: str
    token: InitVar[object]
    language: Literal["sql", "mongo_pipeline"] = "sql"
    dialect: Dialect = "postgres"  # the executor refuses a connection of another kind

    def __post_init__(self, token: object) -> None:
        if token is not GUARD_TOKEN:
            raise TypeError("GuardedQuery can only be created by the guard")


@dataclass(frozen=True)
class GuardDecision:
    """The verdict. If `ok` is False, `rule` is the check that failed and `reasons` says why."""

    ok: bool
    guarded: GuardedQuery | None = None
    rule: str | None = None
    reasons: tuple[str, ...] = ()


class Rejected(Exception):
    """Raised inside the guard to stop at the first failed rule. Never leaves check()."""

    def __init__(self, rule: str, reason: str) -> None:
        super().__init__(reason)
        self.rule = rule
        self.reason = reason
