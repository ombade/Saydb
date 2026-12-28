"""MongoDB behind the same interface as the SQL databases (LLD 22)."""

from collections.abc import Callable, Iterable, Iterator
from contextlib import closing, contextmanager
from typing import TYPE_CHECKING, Any, Literal

from pymongo.errors import PyMongoError

from dbsay.adapters.base import ConnectionInfo
from dbsay.adapters.mongodb.introspect import MongoValueReader, introspect_mongodb
from dbsay.adapters.mongodb.privileges import SYSTEM_DATABASES, check_mongodb
from dbsay.adapters.sql.privileges import PrivilegeReport
from dbsay.errors import ConfigError, QueryFailed
from dbsay.ingestion.relationships import OverlapReader
from dbsay.models import Dialect, RawTable, TableRef

if TYPE_CHECKING:
    from pymongo import MongoClient

    Client = MongoClient[dict[str, Any]]

Connect = Callable[[], "Client"]


class _NoOverlaps:
    """Until P5-04: references are not looked for in MongoDB yet."""

    def count_overlap(
        self, source: TableRef, column: str, target: TableRef, target_column: str
    ) -> tuple[int, int]:
        return 0, 0


class MongoDBSource:
    def __init__(self, client: "Client", databases: list[str]) -> None:
        self._client = client
        self._databases = databases
        self.values = MongoValueReader(client)
        self.overlaps: OverlapReader = _NoOverlaps()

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

    def close(self) -> None:
        """Nothing is kept open between calls."""


def _command(client: "Client", name: Literal["connectionStatus", "buildInfo"]) -> dict[str, Any]:
    try:
        return client.admin.command(name)
    except PyMongoError as error:
        failure = QueryFailed(f"the server refused the {name} command ({type(error).__name__})")
    raise failure
