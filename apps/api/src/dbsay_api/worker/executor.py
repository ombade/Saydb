"""Executor tasks: the only code that opens a customer database (LLD 15.1).

Each task gets the connection still sealed, opens its DSN in memory with the master key, connects
through the egress guard with the executor's own egress settings (never ones from the message),
and closes the connection before it answers. SQL is checked by the guard again here, against the
context in the message, and what runs is the statement this check wrote out.

Tasks are acknowledged when they arrive and never delivered twice: the caller waits for the
answer and gives up after its timeout, and a write must not run a second time.
"""

import logging
from collections.abc import Callable, Mapping
from dataclasses import asdict
from typing import Any, Literal

from celery import Task
from dbsay.adapters.base import ConnectionInfo, DatabaseAdapter, ExplainResult
from dbsay.adapters.registry import open_adapter
from dbsay.config import EgressConfig
from dbsay.errors import ConfigError, DbSayError, GuardRejected, WriteConflict
from dbsay.guard import GuardContext, GuardedQuery, check
from dbsay.security.crypto import KeyProvider
from pydantic import SecretStr

from dbsay_api.credentials import SealedConnection, open_sealed
from dbsay_api.worker import wire
from dbsay_api.worker.celery_app import DbSayCelery, WorkerContext
from dbsay_api.worker.snapshot import SnapshotOptions, record_snapshot

logger = logging.getLogger(__name__)

PREFIX = "dbsay.executor."
CHECK_CONNECTION = PREFIX + "check_connection"
CHECK_PRIVILEGES = PREFIX + "check_privileges"
SNAPSHOT = PREFIX + "snapshot"
LIST_TABLES = PREFIX + "list_tables"
RUN_READ = PREFIX + "run_read"
EXPLAIN = PREFIX + "explain"
PREVIEW_WRITE = PREFIX + "preview_write"
RUN_WRITE = PREFIX + "run_write"
COMMIT_WAIT_S = 30  # how long a write holds its transaction open for the API to record it
HANDSHAKE_TTL_S = 600
COMMIT = b"commit"

Sealed = Mapping[str, Any]
Wire = Mapping[str, Any]


def transaction_key(handshake: str) -> str:
    return f"dbsay:write:{handshake}:transaction"


def go_key(handshake: str) -> str:
    return f"dbsay:write:{handshake}:go"


def check_connection(context: WorkerContext, sealed: Sealed) -> wire.Envelope:
    return _answer(context, sealed, lambda adapter: _plain_dict(adapter.check_connection()))


def check_privileges(
    context: WorkerContext, sealed: Sealed, schemas: list[str] | None
) -> wire.Envelope:
    return _answer(
        context,
        sealed,
        lambda adapter: wire.privileges_to_wire(adapter.check_privileges(schemas)),
    )


def snapshot(
    context: WorkerContext,
    sealed: Sealed,
    schemas: list[str] | None,
    known: list[list[str]],
    options: Wire,
) -> wire.Envelope:
    known_tables = {(name, digest) for name, digest in known}

    def work(adapter: DatabaseAdapter) -> object:
        with adapter.source(schemas) as source:
            found = record_snapshot(source, known_tables, SnapshotOptions.model_validate(options))
        return found.model_dump(mode="json", by_alias=True)

    return _answer(context, sealed, work)


def list_tables(context: WorkerContext, sealed: Sealed, schemas: list[str] | None) -> wire.Envelope:
    """The table structures only: catalog queries, no value read. For the ingestion estimate."""

    def work(adapter: DatabaseAdapter) -> object:
        with adapter.source(schemas) as source:
            return [table.model_dump(mode="json", by_alias=True) for table in source.tables()]

    return _answer(context, sealed, work)


def run_read(
    context: WorkerContext, sealed: Sealed, sql: str, guard: Wire, limits: Wire
) -> wire.Envelope:
    def work(adapter: DatabaseAdapter) -> object:
        guarded, _ = _checked(sql, guard, "read")
        result = adapter.run_read(guarded, wire.read_limits_from_wire(limits))
        return wire.read_result_to_wire(result)

    return _answer(context, sealed, work)


def explain(
    context: WorkerContext, sealed: Sealed, sql: str, guard: Wire, limits: Wire
) -> wire.Envelope:
    def work(adapter: DatabaseAdapter) -> object:
        guarded, _ = _checked(sql, guard, "read")
        return _plain_dict(adapter.explain(guarded, wire.read_limits_from_wire(limits)))

    return _answer(context, sealed, work)


def preview_write(
    context: WorkerContext, sealed: Sealed, sql: str, guard: Wire, limits: Wire
) -> wire.Envelope:
    def work(adapter: DatabaseAdapter) -> object:
        guarded, guard_context = _checked(sql, guard, "write")
        preview, ids_hash = adapter.preview_write(
            guarded, guard_context, wire.write_limits_from_wire(limits)
        )
        return {"preview": wire.plain(preview.model_dump(mode="python")), "ids_hash": ids_hash}

    return _answer(context, sealed, work)


def run_write(
    context: WorkerContext,
    sealed: Sealed,
    sql: str,
    guard: Wire,
    expected: Wire,
    limits: Wire,
    handshake: str,
) -> wire.Envelope:
    """Run an approved write. Before COMMIT the transaction id goes to the API through Redis,
    and the write commits only once the API answers that it has recorded it."""

    def before_commit(transaction_id: str) -> None:
        context.redis.rpush(transaction_key(handshake), transaction_id)
        context.redis.expire(transaction_key(handshake), HANDSHAKE_TTL_S)
        reply = context.redis.blpop([go_key(handshake)], timeout=COMMIT_WAIT_S)
        if reply is None or reply[1] not in (COMMIT, COMMIT.decode()):
            raise WriteConflict("the API didn't record the transaction, so it was rolled back")

    def work(adapter: DatabaseAdapter) -> object:
        guarded, guard_context = _checked(sql, guard, "write")
        return adapter.run_write(
            guarded,
            guard_context,
            expected_rows=int(expected["rows"]),
            expected_ids=str(expected["ids"]),
            limits=wire.write_limits_from_wire(limits),
            before_commit=before_commit,
        )

    return _answer(context, sealed, work)


def register_executor_tasks(app: DbSayCelery) -> None:
    """Register every executor task on `app`, each one calling the function of the same name."""
    tasks: dict[str, Callable[..., wire.Envelope]] = {
        CHECK_CONNECTION: check_connection,
        CHECK_PRIVILEGES: check_privileges,
        SNAPSHOT: snapshot,
        LIST_TABLES: list_tables,
        RUN_READ: run_read,
        EXPLAIN: explain,
        PREVIEW_WRITE: preview_write,
        RUN_WRITE: run_write,
    }
    for name, function in tasks.items():
        _register(app, name, function)


def _register(app: DbSayCelery, name: str, function: Callable[..., wire.Envelope]) -> None:
    @app.task(name=name, bind=True, shared=False, acks_late=False, reject_on_worker_lost=False)  # type: ignore[untyped-decorator]
    def task(task: Task, *args: Any) -> wire.Envelope:  # noqa: ANN401 - JSON arguments
        owner = task.app
        assert isinstance(owner, DbSayCelery)  # noqa: S101 - registered on one
        return function(owner.require_context(), *args)


def _answer(
    context: WorkerContext, sealed: Sealed, work: Callable[[DatabaseAdapter], object]
) -> wire.Envelope:
    try:
        adapter = _open(context, sealed)
        try:
            return wire.ok(work(adapter))
        finally:
            adapter.close()
    except DbSayError as error:
        return wire.failure(error)
    except Exception as error:
        logger.error("executor task failed with %s", type(error).__name__)
        return wire.unexpected(error)


def _open(context: WorkerContext, sealed_wire: Sealed) -> DatabaseAdapter:
    if context.keys is None:
        raise ConfigError("the executor started without the master key")
    return open_sealed_adapter(context.keys, context.egress, wire.sealed_from_wire(sealed_wire))


def open_sealed_adapter(
    keys: KeyProvider, egress: EgressConfig, sealed: SealedConnection
) -> DatabaseAdapter:
    """Decrypt the DSNs in memory and open an adapter whose connections go through egress.

    Raises DecryptionFailed, EgressBlocked, ConnectionFailed and ConfigError.
    """
    read = open_sealed(keys, sealed, "read")
    if read is None:
        raise ConfigError("the connection has no read credential")
    write = open_sealed(keys, sealed, "write")
    adapter = open_adapter(SecretStr(read), SecretStr(write) if write else None, egress)
    if adapter.dialect != sealed.dialect:
        adapter.close()
        raise ConfigError("the connection string is for another kind of database than recorded")
    return adapter


def _checked(
    sql: str, guard: Wire, kind: Literal["read", "write"]
) -> tuple[GuardedQuery, GuardContext]:
    context = wire.context_from_wire(guard)
    decision = check(sql, context)
    if not decision.ok or decision.guarded is None:
        raise GuardRejected("the executor's guard refused it: " + "; ".join(decision.reasons))
    if decision.guarded.kind != kind:
        raise GuardRejected(f"the executor was sent a {decision.guarded.kind} as a {kind}")
    return decision.guarded, context


def _plain_dict(value: ConnectionInfo | ExplainResult) -> dict[str, Any]:
    return {key: wire.plain(item) for key, item in asdict(value).items()}
