"""Errors shown to callers (LLD section 18). Messages must already be scrubbed."""


class DbSayError(Exception):
    code = "error"

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


class GuardRejected(DbSayError):
    """The SQL didn't pass the guard."""

    code = "guard_rejected"


class QueryFailed(DbSayError):
    """The database refused the query. `sqlstate` is its five-character error code, if any."""

    code = "query_failed"

    def __init__(self, message: str, hint: str | None = None, sqlstate: str | None = None) -> None:
        super().__init__(message, hint)
        self.sqlstate = sqlstate

    @property
    def missing_object(self) -> bool:
        """True for an unknown table or column, which means the stored schema may be out of date."""
        return self.sqlstate in {"42P01", "42703"}


class QueryTimeout(DbSayError):
    code = "query_timeout"


class EgressBlocked(DbSayError):
    """The connection string points somewhere the server must not connect to."""

    code = "egress_blocked"


class ConnectionFailed(DbSayError):
    code = "connection_failed"
