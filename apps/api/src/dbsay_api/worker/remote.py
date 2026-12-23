"""A DatabaseAdapter that runs every call as an executor task (LLD 15.1).

The API and the pipeline worker use it in place of a real adapter, so the SDK's pipeline, write
flow and ingestion work unchanged while no customer connection is opened in their process.
"""

import time
from collections.abc import Callable, Collection
from contextlib import AbstractContextManager, nullcontext
from typing import Any, cast

from celery.exceptions import TimeoutError as CeleryTimeout
from celery.result import AsyncResult
from dbsay.adapters.base import (
    ConnectionInfo,
    ExplainResult,
    ReadLimits,
    ReadResult,
    Source,
)
from dbsay.adapters.sql.privileges import PrivilegeReport
from dbsay.errors import ConfigError, ConnectionFailed, WriteOutcomeUnknown
from dbsay.guard import GuardContext, GuardedQuery
from dbsay.ids import new_id
from dbsay.ingestion.pipeline import ready_version
from dbsay.models import Dialect, RawTable
from dbsay.pipeline.orchestrator import Catalog
from dbsay.store.base import StateStore
from dbsay.writes.models import WriteLimits, WritePreview
from redis import Redis

from dbsay_api.credentials import SealedConnection
from dbsay_api.worker import executor, wire
from dbsay_api.worker.celery_app import DbSayCelery
from dbsay_api.worker.executor import COMMIT, HANDSHAKE_TTL_S, go_key, transaction_key
from dbsay_api.worker.snapshot import Snapshot, SnapshotOptions, SnapshotSource

DEFAULT_TIMEOUT_S = 60.0
SNAPSHOT_TIMEOUT_S = 900.0  # a schema with thousands of tables takes minutes to profile


class RemoteAdapter:
    """Reads are checked by the executor against `read_context()`, which gives the guard context
    of the connection's current schema. Without one, this adapter only ingests and writes.

    Raises what a real adapter raises, plus ConnectionFailed when the executor doesn't answer in
    time.
    """

    def __init__(
        self,
        app: DbSayCelery,
        redis: Redis,
        sealed: SealedConnection,
        read_context: Callable[[], GuardContext] | None = None,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        self._app = app
        self._redis = redis
        self._sealed = sealed
        self._read_context = read_context
        self._timeout_s = timeout_s

    @property
    def dialect(self) -> Dialect:
        return cast(Dialect, self._sealed.dialect)

    @property
    def writes_enabled(self) -> bool:
        return self._sealed.write_dsn is not None

    def check_connection(self) -> ConnectionInfo:
        return wire.info_from_wire(self._call(executor.CHECK_CONNECTION))

    def check_privileges(self, schemas: list[str] | None = None) -> PrivilegeReport:
        return wire.privileges_from_wire(self._call(executor.CHECK_PRIVILEGES, schemas))

    def snapshot(
        self,
        schemas: list[str] | None,
        known: Collection[tuple[str, str]],
        options: SnapshotOptions,
    ) -> Snapshot:
        """Read the schema in the executor, profiling only tables not in `known`."""
        answer = self._call(
            executor.SNAPSHOT,
            schemas,
            [list(item) for item in known],
            options.model_dump(),
            timeout_s=max(self._timeout_s, SNAPSHOT_TIMEOUT_S),
        )
        return Snapshot.model_validate(answer)

    def tables(self, schemas: list[str] | None) -> list[RawTable]:
        """The table structures, read by the executor without reading any value."""
        answer = self._call(executor.LIST_TABLES, schemas, timeout_s=SNAPSHOT_TIMEOUT_S)
        return [RawTable.model_validate(item) for item in answer]

    def source(self, schemas: list[str] | None = None) -> AbstractContextManager[Source]:
        """A snapshot of every table, profiled with default settings. Ingestion in the pipeline
        worker calls `snapshot` itself, to skip the tables it already has."""
        return nullcontext(SnapshotSource(self.snapshot(schemas, (), SnapshotOptions())))

    def run_read(self, guarded: GuardedQuery, limits: ReadLimits | None = None) -> ReadResult:
        _require(guarded, "read")
        answer = self._call(executor.RUN_READ, *self._read_arguments(guarded, limits))
        return wire.read_result_from_wire(answer)

    def explain(self, guarded: GuardedQuery, limits: ReadLimits | None = None) -> ExplainResult:
        _require(guarded, "read")
        return wire.explain_from_wire(
            self._call(executor.EXPLAIN, *self._read_arguments(guarded, limits))
        )

    def preview_write(
        self, guarded: GuardedQuery, context: GuardContext, limits: WriteLimits
    ) -> tuple[WritePreview, str]:
        _require(guarded, "write")
        answer = self._call(
            executor.PREVIEW_WRITE,
            guarded.sql,
            wire.context_to_wire(context),
            wire.limits_to_wire(limits),
        )
        return WritePreview.model_validate(answer["preview"]), str(answer["ids_hash"])

    def run_write(
        self,
        guarded: GuardedQuery,
        context: GuardContext,
        *,
        expected_rows: int,
        expected_ids: str,
        limits: WriteLimits,
        before_commit: Callable[[str], None],
    ) -> str:
        """Pass the executor's transaction id to `before_commit`, then tell it to commit.

        If `before_commit` raises, the executor is told to stop and nothing is committed. If the
        executor goes quiet after it was told to commit, nobody can say whether the write was
        saved, so this raises WriteOutcomeUnknown.
        """
        _require(guarded, "write")
        handshake = new_id()
        result = self._send(
            executor.RUN_WRITE,
            guarded.sql,
            wire.context_to_wire(context),
            {"rows": expected_rows, "ids": expected_ids},
            wire.limits_to_wire(limits),
            handshake,
        )
        told_to_commit = self._relay_transaction(result, handshake, before_commit)
        try:
            return str(wire.unwrap(self._wait(result, self._timeout_s)))
        except ConnectionFailed:
            if told_to_commit:
                raise WriteOutcomeUnknown(
                    "the executor stopped answering after it was told to commit",
                    hint="Check the transaction id in the write's record against the database.",
                ) from None
            raise

    def close(self) -> None:
        """Nothing is kept open: every task opens and closes its own connection."""

    def _relay_transaction(
        self, result: AsyncResult, handshake: str, before_commit: Callable[[str], None]
    ) -> bool:
        deadline = time.monotonic() + self._timeout_s
        while time.monotonic() < deadline:
            popped = self._redis.blpop([transaction_key(handshake)], timeout=1)
            if popped is not None:
                try:
                    before_commit(_text(popped[1]))
                except BaseException:
                    self._answer(handshake, b"stop")
                    raise
                self._answer(handshake, COMMIT)
                return True
            if result.ready():
                return False  # it failed before it got to the commit
        self._answer(handshake, b"stop")
        return False

    def _answer(self, handshake: str, reply: bytes) -> None:
        self._redis.rpush(go_key(handshake), reply)
        self._redis.expire(go_key(handshake), HANDSHAKE_TTL_S)

    def _read_arguments(self, guarded: GuardedQuery, limits: ReadLimits | None) -> list[Any]:
        if self._read_context is None:
            raise ConfigError("this connection's adapter was built without a schema for reads")
        return [
            guarded.sql,
            wire.context_to_wire(self._read_context()),
            wire.limits_to_wire(limits or ReadLimits()),
        ]

    def _call(self, name: str, *args: Any, timeout_s: float | None = None) -> Any:  # noqa: ANN401 - each task answers its own shape
        timeout = timeout_s or self._timeout_s
        return wire.unwrap(self._wait(self._send(name, *args, expires_s=timeout), timeout))

    def _send(self, name: str, *args: Any, expires_s: float | None = None) -> AsyncResult:  # noqa: ANN401 - JSON arguments
        # A task nobody waits for any more is dropped instead of run late.
        return self._app.send_task(
            name,
            args=[wire.sealed_to_wire(self._sealed), *args],
            expires=expires_s or self._timeout_s,
        )

    def _wait(self, result: AsyncResult, timeout_s: float) -> wire.Envelope:
        try:
            answer = result.get(timeout=timeout_s, disable_sync_subtasks=False)
        except CeleryTimeout:
            raise ConnectionFailed(
                f"the executor didn't answer within {timeout_s:.0f} s",
                hint="Check that an executor worker is running and can reach the queue.",
            ) from None
        finally:
            result.forget()
        return cast(wire.Envelope, answer)


def schema_read_context(
    store: StateStore, connection_id: str, info: ConnectionInfo, row_cap: int
) -> Callable[[], GuardContext]:
    """The read context of the connection's active schema, as the SDK's pipeline builds it.

    Every table is in it: the executor's check is about what may run on the database, and
    which tables one person may read was already checked in the API.
    """

    def build() -> GuardContext:
        version = ready_version(store, connection_id)
        catalog = Catalog(store.tables(version), store.relationships(version))
        return catalog.guard_context(info.default_schema, row_cap, info.dialect)

    return build


def _require(guarded: GuardedQuery, kind: str) -> None:
    if not isinstance(guarded, GuardedQuery) or guarded.kind != kind:
        raise TypeError(f"only a GuardedQuery {kind} can be sent to the executor")


def _text(value: bytes | str) -> str:
    return value.decode() if isinstance(value, bytes) else value
