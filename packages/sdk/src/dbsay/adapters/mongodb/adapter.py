"""MongoDB behind the same interface as the SQL databases (LLD 22)."""

from collections.abc import Callable, Iterable, Iterator
from contextlib import closing, contextmanager
from typing import TYPE_CHECKING, Any, Literal

from pymongo.errors import PyMongoError

from dbsay.adapters.base import ConnectionInfo, ExplainResult, ReadLimits, ReadResult
from dbsay.adapters.mongodb.introspect import MongoValueReader, introspect_mongodb
from dbsay.adapters.mongodb.overlaps import MongoOverlapReader
from dbsay.adapters.mongodb.privileges import SYSTEM_DATABASES, check_mongodb
from dbsay.adapters.mongodb.read import check_is_read, explain_pipeline, run_pipeline
from dbsay.adapters.mongodb.writes import check_is_change, preview_change, run_change
from dbsay.adapters.sql.privileges import PrivilegeReport
from dbsay.errors import ConfigError, QueryFailed, WritesDisabled
from dbsay.guard import GuardContext, GuardedQuery
from dbsay.models import Dialect, RawTable
from dbsay.writes.models import WriteLimits, WritePreview

if TYPE_CHECKING:
    from pymongo import MongoClient

    Client = MongoClient[dict[str, Any]]

Connect = Callable[[], "Client"]


class MongoDBSource:
    def __init__(self, client: "Client", databases: list[str]) -> None:
        self._client = client
        self._databases = databases
        self.values = MongoValueReader(client)
        self.overlaps = MongoOverlapReader(client)

    def tables(self) -> Iterable[RawTable]:
        return introspect_mongodb(self._client, self._databases)


class MongoDBAdapter:
    """`read` and `write` open a new client each time; `write` is None without writes.

    `database` is the one the connection string names. Collections without a database name are
    looked up there, as unqualified tables are in the default schema.
    """

    dialect: Dialect = "mongodb"

    def __init__(self, database: str, read: Connect, write: Connect | None = None) -> None:
        if not database or database in SYSTEM_DATABASES:
            raise ConfigError(
                "the MongoDB connection string has to name your database",
                hint="Put it after the host: mongodb+srv://user:password@host/shop?authSource=admin",
            )
        self._database = database
        self._read = read
        self._write = write

    @property
    def writes_enabled(self) -> bool:
        return self._write is not None

    def check_connection(self) -> ConnectionInfo:
        with closing(self._read()) as client:
            status = _command(client, "connectionStatus")
            version = _command(client, "buildInfo")["version"]
        users = status["authInfo"]["authenticatedUsers"]
        user = users[0]["user"] if users else ""
        return ConnectionInfo("mongodb", version, self._database, user, self._database)

    def check_privileges(self, schemas: list[str] | None = None) -> PrivilegeReport:
        """`schemas` are databases, and only matter to the fix script."""
        with closing(self._read()) as client:
            return check_mongodb(client, schemas or [self._database])

    @contextmanager
    def source(self, schemas: list[str] | None = None) -> Iterator[MongoDBSource]:
        """`schemas` are databases; by default only the one in the connection string is read."""
        with closing(self._read()) as client:
            yield MongoDBSource(client, schemas or [self._database])

    def run_read(self, guarded: GuardedQuery, limits: ReadLimits | None = None) -> ReadResult:
        check_is_read(guarded)
        with closing(self._read()) as client:
            return run_pipeline(client, guarded, limits or ReadLimits())

    def explain(self, guarded: GuardedQuery, limits: ReadLimits | None = None) -> ExplainResult:
        check_is_read(guarded)
        with closing(self._read()) as client:
            return explain_pipeline(client, guarded, limits or ReadLimits())

    def preview_write(
        self, guarded: GuardedQuery, context: GuardContext, limits: WriteLimits
    ) -> tuple[WritePreview, str]:
        self._write_credential()
        check_is_change(guarded)
        with closing(self._read()) as client:
            return preview_change(client, guarded, context, limits)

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
        connect = self._write_credential()
        check_is_change(guarded)
        with closing(connect()) as client:
            return run_change(
                client,
                guarded,
                context,
                expected_rows=expected_rows,
                expected_ids=expected_ids,
                limits=limits,
                before_commit=before_commit,
            )

    def close(self) -> None:
        """Nothing is kept open between calls."""

    def _write_credential(self) -> Connect:
        if self._write is None:
            raise WritesDisabled(
                "writes are turned off, because this connection has no write credential",
                hint="Set a write DSN that uses its own database user.",
            )
        return self._write


def _command(client: "Client", name: Literal["connectionStatus", "buildInfo"]) -> dict[str, Any]:
    try:
        return client.admin.command(name)
    except PyMongoError as error:
        failure = QueryFailed(f"the server refused the {name} command ({type(error).__name__})")
    raise failure
