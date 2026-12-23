"""Wrap every tenant's data key with a new master key. Credentials themselves don't change.

    export DBSAY_API_ADMIN_URL=postgresql+psycopg://postgres:...@host/platform
    export DBSAY_MASTER_KEY=<current key>  DBSAY_NEW_MASTER_KEY=<new key>
    python -m dbsay_api.rotate_master_key

It needs a role that bypasses row-level security, because it has to see every tenant; the
app role can't. All tenants change in one transaction, or none do. Afterwards, deploy the API
with the new key as DBSAY_MASTER_KEY.
"""

import os
import sys

from dbsay.errors import DbSayError
from dbsay.security.crypto import MASTER_KEY_VARIABLE, KeyProvider, LocalKeyProvider
from sqlalchemy import create_engine, text

from dbsay_api.credentials import tenant_context

NEW_KEY_VARIABLE = "DBSAY_NEW_MASTER_KEY"


def rotate(admin_url: str, old: KeyProvider, new: KeyProvider) -> int:
    """Re-wrap each tenant's data key; return how many. Raises DecryptionFailed and changes
    nothing if any key doesn't unwrap with `old`."""
    engine = create_engine(admin_url)
    try:
        with engine.begin() as connection:
            rows = connection.execute(
                text("select id, wrapped_data_key from tenants order by id for update")
            ).all()
            for row in rows:
                context = tenant_context(str(row.id))
                data_key = old.unwrap(bytes(row.wrapped_data_key), context)
                connection.execute(
                    text("update tenants set wrapped_data_key = :key where id = :id"),
                    {"key": new.wrap(data_key, context), "id": row.id},
                )
            return len(rows)
    finally:
        engine.dispose()


def main() -> int:
    url = os.environ.get("DBSAY_API_ADMIN_URL")
    if not url:
        sys.stderr.write(
            "set DBSAY_API_ADMIN_URL to a database URL that bypasses row-level security\n"
        )
        return 2
    try:
        old = LocalKeyProvider.from_environment()
        new = LocalKeyProvider.from_environment(
            {MASTER_KEY_VARIABLE: os.environ.get(NEW_KEY_VARIABLE, "")}
        )
        count = rotate(url, old, new)
    except DbSayError as error:
        sys.stderr.write(f"{error.code}: {error.message}\n")
        return 1
    sys.stdout.write(f"re-wrapped the data keys of {count} workspaces\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
