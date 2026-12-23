"""Run the platform database migrations as the owner role.

    export DBSAY_API_MIGRATION_URL=postgresql+psycopg://dbsay_owner:...@host/platform
    python -m dbsay_api.migrate

The API itself never migrates: it logs in as dbsay_app, which can't create or alter tables.
"""

import os
import sys

from alembic import command
from alembic.config import Config


def config(url: str) -> Config:
    """An Alembic config for the migrations in this package, without an alembic.ini."""
    alembic = Config()
    alembic.set_main_option("script_location", "dbsay_api:migrations")
    # Alembic reads options with configparser, where % starts an interpolation.
    alembic.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return alembic


def upgrade(url: str, revision: str = "head") -> None:
    """Bring the database to `revision`."""
    command.upgrade(config(url), revision)


def downgrade(url: str, revision: str = "base") -> None:
    """Undo migrations down to `revision`; "base" drops every platform table."""
    command.downgrade(config(url), revision)


def main() -> int:
    url = os.environ.get("DBSAY_API_MIGRATION_URL")
    if not url:
        sys.stderr.write("set DBSAY_API_MIGRATION_URL to the owner role's database URL\n")
        return 2
    upgrade(url)
    return 0


if __name__ == "__main__":
    sys.exit(main())
