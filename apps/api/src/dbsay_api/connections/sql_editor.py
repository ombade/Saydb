"""POST /v1/connections/{id}/sql: one read-only statement a person typed (LLD 15.2). On MongoDB it
is the JSON of LLD 22.1.

The statement goes through the guard with the caller's tables, and what runs is the SQL the guard
wrote out. No model is involved. Every attempt leaves an audit entry with the tables, the outcome
and the time, never the SQL: typed statements hold values, and admins read the audit log.
"""

import math
from dataclasses import dataclass, replace
from typing import Any

from dbsay.adapters.base import ConnectionInfo, ReadLimits, ReadResult
from dbsay.config import ExecutionConfig
from dbsay.errors import DbSayError, GuardRejected, QueryFailed
from dbsay.guard import GuardContext, GuardDecision, GuardedQuery, check
from dbsay.ingestion.pipeline import ready_version
from dbsay.pipeline.orchestrator import Catalog
from dbsay.pipeline.result_checks import check_result
from dbsay.types import ResultWarning
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlglot.errors import SqlglotError

from dbsay_api.audit import record_audit
from dbsay_api.auth.dependencies import Principal, engine_of
from dbsay_api.connections.ask import stored_info, table_refs
from dbsay_api.connections.records import get_connection
from dbsay_api.connections.schema import visible_tables
from dbsay_api.connections.sql_library import Run, add_to_history
from dbsay_api.credentials import SealedConnection, load_sealed_connection
from dbsay_api.databases import DatabaseOpener
from dbsay_api.platform_db import tenant_transaction
from dbsay_api.services import Services, databases_of
from dbsay_api.store import PostgresStateStore
from dbsay_api.worker.wire import plain

SQL_RUN = "sql.run"  # the audit action
READS_ONLY = (
    "The SQL editor only reads. To change rows, describe the change in Ask, where it is"
    " previewed and approved before it runs."
)
HINTS = {
    "size": "Shorten the statement.",
    "parse": "Check the syntax near the place the message names.",
    "single_statement": "Select one statement and run it on its own.",
    "statement_type": READS_ONLY,
    "hidden_write": READS_ONLY,
    "blocked_clause": f"Write a plain SELECT that names its columns. {READS_ONLY}",
    "function": "Use a built-in function that only computes a value.",
    "table": "The Schema page lists the tables you can query. An admin can grant more.",
    "column": "The Schema page lists each table's columns.",
    "fan_out": "Aggregate in a subquery first, then join.",
}


class SqlRefused(GuardRejected):
    """The guard refused a typed statement. `rule` is the check that failed (LLD 10)."""

    def __init__(self, decision: GuardDecision) -> None:
        self.rule = decision.rule or "parse"
        super().__init__("; ".join(decision.reasons), hint=HINTS.get(self.rule))


class SqlIn(BaseModel):
    """The guard refuses an empty statement and one over 20 KB, and says why. The limit here is
    above that, so its reason is the one people see for anything but a very long paste."""

    model_config = ConfigDict(extra="forbid")

    sql: str = Field(max_length=32_000)

    @field_validator("sql")
    @classmethod
    def _no_nul(cls, value: str) -> str:
        # The Postgres driver passes a C string, which ends at the first NUL.
        if "\0" in value:
            raise ValueError("the statement has a NUL character")
        return value


class SqlOut(BaseModel):
    """`sql` is the statement that ran, written out by the guard with its row limit. Values JSON
    has no type for are text, as in the `rows` event of /ask."""

    columns: list[str]
    rows: list[list[Any]]
    truncated: bool
    sql: str
    elapsed_ms: int
    warnings: list[ResultWarning]


@dataclass(frozen=True)
class Editor:
    """One caller's read access to one connection: what a statement is checked against, and
    what it runs with."""

    connection_id: str
    databases: DatabaseOpener
    sealed: SealedConnection
    catalog: Catalog
    context: GuardContext


def open_editor(found: Services, principal: Principal, connection_id: str) -> Editor:
    """Raises NotFound, and IngestionIncomplete before the schema is read."""
    databases = databases_of(found)
    engine = engine_of(found)
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        connection_id = get_connection(connection, connection_id).id
        sealed = load_sealed_connection(connection, principal.tenant_id, connection_id)
        info = stored_info(connection, connection_id)
        visible = visible_tables(connection, principal, connection_id)
    store = PostgresStateStore(engine, principal.tenant_id)
    version = ready_version(store, connection_id)
    catalog = Catalog(store.tables(version), store.relationships(version))
    context = editor_context(catalog, info, visible)
    return Editor(connection_id, databases, sealed, catalog, context)


def run_guarded(editor: Editor, guarded: GuardedQuery) -> ReadResult:
    """Run a checked statement with the read credential, the row cap and the time limit."""
    limits = ReadLimits(ExecutionConfig().statement_timeout_ms, editor.context.row_cap)
    try:
        # The executor checks again with this same context, so the caller's tables hold there too.
        adapter = editor.databases.open(editor.sealed, lambda: editor.context)
        try:
            return adapter.run_read(guarded, limits)
        finally:
            adapter.close()
    except DbSayError as error:
        raise _with_hint(error) from None


def run_sql(found: Services, principal: Principal, connection_id: str, sql: str) -> SqlOut:
    """Check the statement and run it with the read credential.

    Raises NotFound, IngestionIncomplete before the schema is read, SqlRefused, and what a read
    raises: QueryFailed, QueryTimeout, ConnectionFailed, all with scrubbed messages.
    """
    editor = open_editor(found, principal, connection_id)
    decision = check(sql, editor.context)
    if decision.guarded is None:
        refused = SqlRefused(decision)
        details = {"outcome": "refused", "rule": refused.rule}
        with tenant_transaction(
            engine_of(found), principal.tenant_id, principal.user_id
        ) as connection:
            record_audit(connection, principal, SQL_RUN, editor.connection_id, details)
        raise refused

    outcome, result = "internal_error", None
    try:
        result = run_guarded(editor, decision.guarded)
        outcome = "ok"
    except DbSayError as error:
        outcome = error.code
        raise
    finally:
        _record(found, principal, editor.connection_id, sql, decision.guarded, outcome, result)
    return SqlOut(
        columns=list(result.columns),
        rows=[[cell(value) for value in row] for row in result.rows],
        truncated=result.truncated,
        sql=decision.guarded.sql,
        elapsed_ms=round(result.elapsed_ms),
        warnings=result_warnings(decision.guarded, result, editor.catalog),
    )


def editor_context(
    catalog: Catalog, info: ConnectionInfo, visible: frozenset[str] | None
) -> GuardContext:
    """What a typed statement is checked against: always read-only, the whole schema narrowed to
    the caller's tables, with the keys the fan-out check needs."""
    context = catalog.guard_context(info.default_schema, ExecutionConfig().row_cap, info.dialect)
    return replace(context, allowed_tables=table_refs(visible))


def cell(value: object) -> object:
    """A value as JSON can hold it; numbers with exact decimals and dates become text."""
    value = plain(value)
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if value is None or isinstance(value, str | int | float):
        return value
    if isinstance(value, list):
        return [cell(item) for item in value]
    if isinstance(value, dict):
        return {key: cell(item) for key, item in value.items()}
    return str(value)


def _record(
    found: Services,
    principal: Principal,
    connection_id: str,
    sql: str,
    guarded: GuardedQuery,
    outcome: str,
    result: ReadResult | None,
) -> None:
    """The audit entry, then the caller's history entry. If one can't be saved the request
    fails, so no result is shown without its audit entry. The audit entry has a transaction of
    its own, because the history entry can't be added once the connection has been removed."""
    details = run_details(guarded, outcome, result)
    rows, elapsed_ms = details["rows"], details["elapsed_ms"]
    run = Run(sql=sql, outcome=outcome, row_count=rows, elapsed_ms=elapsed_ms)
    engine = engine_of(found)
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        record_audit(connection, principal, SQL_RUN, connection_id, details)
    with tenant_transaction(engine, principal.tenant_id, principal.user_id) as connection:
        add_to_history(connection, principal, connection_id, run)


def run_details(guarded: GuardedQuery, outcome: str, result: ReadResult | None) -> dict[str, Any]:
    """What the audit log says about a run: never the SQL, which holds values."""
    return {
        "outcome": outcome,
        "tables": sorted(str(table) for table in guarded.tables),
        "rows": len(result.rows) if result else None,
        "truncated": result.truncated if result else None,
        "elapsed_ms": round(result.elapsed_ms) if result else None,
        "guard_version": guarded.guard_version,
    }


def _with_hint(error: DbSayError) -> DbSayError:
    """Ask reads the schema again when a table is missing; here the person is told to."""
    if isinstance(error, QueryFailed) and error.missing_object and error.hint is None:
        hint = "The database may have changed since its schema was read. An admin can refresh it."
        return QueryFailed(error.message, hint, sqlstate=error.sqlstate)
    return error


def result_warnings(
    guarded: GuardedQuery, result: ReadResult, catalog: Catalog
) -> list[ResultWarning]:
    """The result checks of LLD 9.8, as advice."""
    try:
        return check_result(
            guarded,
            result,
            row_estimates={ref: table.row_estimate for ref, table in catalog.raw.items()},
            distinct=catalog.distinct,
            dialect=guarded.dialect,
        )
    except SqlglotError:
        return []  # the checks are advice; a query they can't follow still has its rows
