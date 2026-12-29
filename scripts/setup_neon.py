"""Set up the demo's two Neon projects (P4-04): roles, pgvector, migrations and Pagila.

    uv run python scripts/setup_neon.py

Reads the owner addresses from .env (docs/deploy/accounts.md, step 2) and runs the same SQL files
as the compose databases, with psql from the compose image. New role passwords and the addresses
the API needs go into .env; nothing secret is printed. Safe to run again: what exists is kept.
"""

import os
import secrets
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

import psycopg
from dbsay_api.migrate import upgrade
from dotenv import dotenv_values

ROOT = Path(__file__).parents[1]
ENV_FILE = ROOT / ".env"
IMAGE = "pgvector/pgvector:0.8.1-pg17"
PLATFORM_ADMIN = "DBSAY_DEPLOY_PLATFORM_ADMIN_URL"
SAMPLE_ADMIN = "DBSAY_DEPLOY_SAMPLE_ADMIN_URL"
# Setting in .env: (the admin address it is made from, the role that logs in, SQLAlchemy or not)
ADDRESSES = {
    "DBSAY_DEPLOY_MIGRATION_URL": (PLATFORM_ADMIN, "dbsay_owner", True),
    "DBSAY_DEPLOY_DATABASE_URL": (PLATFORM_ADMIN, "dbsay_app", True),
    "DBSAY_DEPLOY_SAMPLE_READ_DSN": (SAMPLE_ADMIN, "dbsay_read", False),
    "DBSAY_DEPLOY_SAMPLE_WRITE_DSN": (SAMPLE_ADMIN, "dbsay_write", False),
}


def address(admin_url: str, role: str, password: str, sqlalchemy: bool) -> str:
    """The admin address with another login."""
    parts = urlsplit(admin_url)
    host = parts.netloc.rpartition("@")[2]
    scheme = "postgresql+psycopg" if sqlalchemy else "postgresql"
    return urlunsplit(parts._replace(scheme=scheme, netloc=f"{role}:{quote(password)}@{host}"))


def password_of(url: str) -> str:
    return urlsplit(url).password or ""


def add_addresses(values: dict[str, str]) -> None:
    """Make the missing addresses, each with a new password, and append them to .env."""
    missing = {
        name: address(values[admin], role, secrets.token_hex(24), sqlalchemy)
        for name, (admin, role, sqlalchemy) in ADDRESSES.items()
        if not values.get(name)
    }
    if not missing:
        return
    with ENV_FILE.open("a", encoding="utf-8") as file:
        file.write("\n# Written by scripts/setup_neon.py\n")
        file.writelines(f"{name}={value}\n" for name, value in missing.items())
    values.update(missing)
    say(f"added to .env: {', '.join(missing)}")


def say(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def exists(url: str, query: str) -> bool:
    with psycopg.connect(url, connect_timeout=30) as connection:
        row = connection.execute(query).fetchone()
    return bool(row and row[0])


def in_psql(url: str, command: str, text: str = "", **variables: str) -> None:
    """Run a shell command in the Postgres image, with `infra` mounted and the address in its
    environment, so that no password shows in a process list."""
    environment = {"POSTGRES_USER": urlsplit(url).username or "", "POSTGRES_DB": url, **variables}
    names = [part for name in environment for part in ("-e", name)]
    mount = f"{ROOT / 'infra'}:/infra:ro"
    subprocess.run(  # noqa: S603 - fixed commands, nothing from outside
        ["docker", "run", "--rm", "-i", *names, "-v", mount, IMAGE, "bash", "-c", command],  # noqa: S607
        input=text.encode(),
        env={**os.environ, **environment},
        check=True,
        stdout=subprocess.DEVNULL,
    )


def set_up_platform(values: dict[str, str]) -> None:
    url = values[PLATFORM_ADMIN]
    if exists(
        url, "select count(*) = 2 from pg_roles where rolname in ('dbsay_owner', 'dbsay_app')"
    ):
        say("platform: roles exist")
    else:
        in_psql(
            url,
            "bash /infra/platform/10-roles.sh",
            DBSAY_PLATFORM_OWNER_PASSWORD=password_of(values["DBSAY_DEPLOY_MIGRATION_URL"]),
            DBSAY_PLATFORM_APP_PASSWORD=password_of(values["DBSAY_DEPLOY_DATABASE_URL"]),
        )
        say("platform: roles and pgvector created")
    upgrade(values["DBSAY_DEPLOY_MIGRATION_URL"])
    say("platform: migrations are up to date")


def pagila() -> str:
    """The Pagila scripts in compose's order. The dump gives everything to `postgres`, a role
    Neon doesn't have; without those lines the project's owner role owns it."""
    data = ROOT / "infra/sample-data"
    schema = (data / "downloads/pagila-schema.sql").read_text(encoding="utf-8")
    kept = [line for line in schema.splitlines() if not line.endswith(" OWNER TO postgres;")]
    rest = ("downloads/pagila-data.sql", "pagila/30-comments.sql", "pagila/40-sandbox.sql")
    # The dump empties search_path for its session; the next script expects the default.
    parts = ["\n".join(kept), *((data / name).read_text(encoding="utf-8") for name in rest)]
    return "\nreset search_path;\n".join(parts)


def set_up_sample(values: dict[str, str]) -> None:
    url = values[SAMPLE_ADMIN]
    if exists(url, "select to_regclass('sandbox.payment') is not null"):
        say("sample: Pagila is loaded")
    else:
        # One transaction: a dropped connection leaves nothing half loaded.
        load = 'psql -q -v ON_ERROR_STOP=1 --single-transaction --dbname "$POSTGRES_DB"'
        in_psql(url, load, text=pagila())
        say("sample: Pagila loaded")
    if exists(
        url, "select count(*) = 2 from pg_roles where rolname in ('dbsay_read', 'dbsay_write')"
    ):
        say("sample: roles exist")
    else:
        in_psql(
            url,
            "bash /infra/sample-data/pagila/50-roles.sh",
            DBSAY_READ_PASSWORD=password_of(values["DBSAY_DEPLOY_SAMPLE_READ_DSN"]),
            DBSAY_WRITE_PASSWORD=password_of(values["DBSAY_DEPLOY_SAMPLE_WRITE_DSN"]),
        )
        say("sample: roles created")


def main() -> None:
    values = {name: value for name, value in dotenv_values(ENV_FILE).items() if value}
    missing = [name for name in (PLATFORM_ADMIN, SAMPLE_ADMIN) if name not in values]
    if missing:
        raise SystemExit(f"set {' and '.join(missing)} in .env first: docs/deploy/accounts.md")
    add_addresses(values)
    set_up_platform(values)
    set_up_sample(values)


if __name__ == "__main__":
    main()
