"""How the API gets an adapter for a stored connection: through the executor in full mode, or in
its own process when no queue is configured (development and the demo, LLD 15.1)."""

from collections.abc import Callable
from typing import Protocol

from dbsay.adapters.base import DatabaseAdapter
from dbsay.config import EgressConfig
from dbsay.guard import GuardContext
from dbsay.security.crypto import KeyProvider
from redis import Redis

from dbsay_api.credentials import SealedConnection
from dbsay_api.worker.celery_app import DbSayCelery
from dbsay_api.worker.executor import open_sealed_adapter
from dbsay_api.worker.remote import RemoteAdapter

ReadContext = Callable[[], GuardContext]


class DatabaseOpener(Protocol):
    def open(
        self, sealed: SealedConnection, read_context: ReadContext | None = None
    ) -> DatabaseAdapter:
        """An adapter for one connection. Close it when done."""
        ...


class RemoteOpener:
    """Every call runs as an executor task; this process never sees a DSN."""

    def __init__(self, app: DbSayCelery, redis: Redis) -> None:
        self._app = app
        self._redis = redis

    def open(
        self, sealed: SealedConnection, read_context: ReadContext | None = None
    ) -> DatabaseAdapter:
        return RemoteAdapter(self._app, self._redis, sealed, read_context)


class LocalOpener:
    """Opens the DSNs here, with the same egress guard the executor uses. For a single-process
    setup only: this process then holds the master key and reaches customer databases."""

    def __init__(self, keys: KeyProvider, egress: EgressConfig) -> None:
        self._keys = keys
        self._egress = egress

    def open(
        self, sealed: SealedConnection, read_context: ReadContext | None = None
    ) -> DatabaseAdapter:
        return open_sealed_adapter(self._keys, self._egress, sealed)
