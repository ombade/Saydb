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
        return self.sqlstate in {"42P01", "42703", "42S02", "42S22"}  # Postgres, then MySQL


class QueryTimeout(DbSayError):
    code = "query_timeout"


class EgressBlocked(DbSayError):
    """The connection string points somewhere the server must not connect to."""

    code = "egress_blocked"


class ConnectionFailed(DbSayError):
    code = "connection_failed"


class WritesDisabled(DbSayError):
    """There is no write credential for this connection."""

    code = "writes_disabled"


class WriteConflict(DbSayError):
    """The request or the rows are not what was approved. Nothing was changed."""

    code = "write_conflict"


class ApprovalExpired(DbSayError):
    code = "approval_expired"


class WriteOutcomeUnknown(DbSayError):
    """The write may have been committed. Somebody has to look before it is proposed again."""

    code = "write_outcome_unknown"


class ConfigError(DbSayError):
    """A setting is missing or wrong."""

    code = "config_invalid"


class BudgetExceeded(DbSayError):
    """The question used up its calls, tokens or time."""

    code = "budget_exceeded"


class LLMUnavailable(DbSayError):
    """The model provider is down, rate limited, or refused the request."""

    code = "llm_unavailable"


class GenerationFailed(DbSayError):
    """The model didn't produce something usable within the limits."""

    code = "generation_failed"


class InsecureCredentials(DbSayError):
    """The read credential can write. The hint holds SQL that creates a role that can't."""

    code = "insecure_credentials"


class IngestionIncomplete(DbSayError):
    """The database hasn't been read yet, or not completely."""

    code = "ingestion_incomplete"


class PermissionDenied(DbSayError):
    code = "permission_denied"


class DecryptionFailed(DbSayError):
    """A stored credential was changed, moved to another row, or sealed with another key."""

    code = "decryption_failed"


class StateStoreFailed(DbSayError):
    """dbsay couldn't read or write its own state."""

    code = "state_store_failed"


class NotFound(DbSayError):
    """No record with that id or name here, or none in a state that allows the step."""

    code = "not_found"
