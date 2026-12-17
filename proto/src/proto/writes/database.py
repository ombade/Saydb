"""Opening connections and translating errors for the write flow."""

from collections.abc import Callable

import psycopg
from dbsay.errors import ConnectionFailed, DbSayError, QueryFailed, QueryTimeout, WriteConflict
from dbsay.security.scrub import scrub

from proto.writes.models import WriteLimits

# Opens a new connection each time. For a customer database it has to go through the egress guard.
Connect = Callable[[], psycopg.Connection]


def open_connection(connect: Connect) -> psycopg.Connection:
    try:
        return connect()
    except psycopg.Error as error:
        message = scrub(str(error))
    # Outside the except block, so that the original error isn't attached as context.
    raise ConnectionFailed(f"could not connect to the database: {message}")


def translate(error: psycopg.Error, limits: WriteLimits) -> DbSayError:
    """Return the error to raise instead. Raise it outside the `except` block (see above)."""
    if isinstance(error, psycopg.errors.QueryCanceled):
        return QueryTimeout(f"the statement was stopped after {limits.statement_timeout_ms} ms")
    if isinstance(error, psycopg.errors.LockNotAvailable):
        return QueryTimeout(
            f"another session held the rows for more than {limits.lock_timeout_ms} ms",
            hint="Preview the write again in a moment.",
        )
    if isinstance(error, psycopg.errors.SerializationFailure | psycopg.errors.DeadlockDetected):
        return WriteConflict(
            "another session changed the same rows at the same time", hint="Preview it again."
        )
    return QueryFailed(scrub(str(error)), sqlstate=error.sqlstate)
