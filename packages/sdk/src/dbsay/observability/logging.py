"""Fields that every dbsay log line carries: trace_id, connection_id, stage (LLD 17).

The fields live in a context variable, so they follow the question through threads started with
contextvars.copy_context() and don't leak between questions. Add `TraceFields` to a handler to put
them on its records; dbsay never configures handlers itself.
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

FIELDS = ("trace_id", "connection_id", "stage")

# The one piece of module state: a context variable holds nothing between questions.
_current: ContextVar[dict[str, str]] = ContextVar("dbsay_log_fields", default={})  # noqa: B039


@contextmanager
def log_fields(**fields: str) -> Iterator[None]:
    """Set fields for every log line inside the block, on top of the ones already set."""
    token = _current.set({**_current.get(), **fields})
    try:
        yield
    finally:
        _current.reset(token)


def current_fields() -> dict[str, str]:
    return dict(_current.get())


class TraceFields(logging.Filter):
    """Copies the current fields onto each record. Fields the caller set in `extra` win."""

    def filter(self, record: logging.LogRecord) -> bool:
        fields = _current.get()
        for name in FIELDS:
            if not hasattr(record, name):
                setattr(record, name, fields.get(name))
        return True
