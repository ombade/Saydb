"""MongoDB behind the same interface as the SQL databases (LLD 22)."""

from collections.abc import Callable
from contextlib import closing
from typing import TYPE_CHECKING, Any, Literal

from pymongo.errors import PyMongoError

from dbsay.adapters.base import ConnectionInfo
from dbsay.adapters.mongodb.privileges import SYSTEM_DATABASES, check_mongodb
from dbsay.adapters.sql.privileges import PrivilegeReport
from dbsay.errors import ConfigError, QueryFailed
from dbsay.models import Dialect

if TYPE_CHECKING:
    from pymongo import MongoClient

    Client = MongoClient[dict[str, Any]]

Connect = Callable[[], "Client"]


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

    def close(self) -> None:
        """Nothing is kept open between calls."""


def _command(client: "Client", name: Literal["connectionStatus", "buildInfo"]) -> dict[str, Any]:
    try:
        return client.admin.command(name)
    except PyMongoError as error:
        failure = QueryFailed(f"the server refused the {name} command ({type(error).__name__})")
    raise failure
