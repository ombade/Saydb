"""The platform database connection, scoped to one tenant per transaction (LLD 14.2)."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection, Engine, create_engine, text


def engine_for(url: str) -> Engine:
    """An engine for the app role. `pool_pre_ping` drops connections the server closed."""
    return create_engine(url, pool_pre_ping=True)


@contextmanager
def tenant_transaction(
    engine: Engine, tenant_id: str | None, user_id: str | None = None
) -> Iterator[Connection]:
    """A transaction in which row-level security sees only `tenant_id`'s rows.

    The settings are transaction-local (`set_config(..., true)`), so a pooled connection
    can't carry one tenant's id into the next request. With no tenant, tenant tables look empty.
    """
    with engine.begin() as connection:
        connection.execute(
            text(
                "select set_config('app.tenant_id', :tenant, true),"
                " set_config('app.user_id', :user, true)"
            ),
            {"tenant": tenant_id or "", "user": user_id or ""},
        )
        yield connection
