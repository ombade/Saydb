"""Settings for the local sample databases, read from .env."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from dotenv import dotenv_values

Role = Literal["read", "write", "admin"]
Database = Literal["pagila", "scale", "sakila"]

REPO_ROOT = Path(__file__).parents[3]
DEFAULT_PORTS: dict[Database, int] = {"pagila": 55432, "scale": 55433, "sakila": 53306}


@dataclass(frozen=True)
class Settings:
    """Ports and passwords. Passwords are left out of repr so they can't end up in a notebook."""

    ports: Mapping[Database, int]
    passwords: Mapping[Role, str] = field(repr=False)


def load_settings(env_file: Path = REPO_ROOT / ".env") -> Settings:
    """Read .env, with real environment variables taking precedence.

    Raises RuntimeError naming the missing variable if a password isn't set.
    """
    values = {**dotenv_values(env_file), **os.environ}

    def password(role: Role) -> str:
        name = f"DBSAY_{role.upper()}_PASSWORD"
        value = values.get(name)
        if not value:
            raise RuntimeError(f"{name} is not set. Run `make setup` to create .env.")
        return value

    return Settings(
        ports={
            database: int(values.get(f"DBSAY_{database.upper()}_PORT") or default)
            for database, default in DEFAULT_PORTS.items()
        },
        passwords={
            "read": password("read"),
            "write": password("write"),
            "admin": password("admin"),
        },
    )
