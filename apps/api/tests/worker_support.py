"""What the tests that run Celery workers share: Redis, Pagila connection strings, egress."""

import os
from pathlib import Path

from dbsay.config import EgressConfig
from dbsay.evals.local import USERS, Role, load_settings
from dotenv import dotenv_values


def redis_url() -> str:
    values = {**dotenv_values(Path(__file__).parents[3] / ".env"), **os.environ}
    port = values.get("DBSAY_REDIS_PORT") or 56379
    return f"redis://:{values['DBSAY_REDIS_PASSWORD']}@127.0.0.1:{port}/0"


def pagila_dsn(role: Role, database: str = "pagila", host: str = "127.0.0.1") -> str:
    settings = load_settings()
    user, password = USERS[role], settings.passwords[role]
    return f"postgresql://{user}:{password}@{host}:{settings.ports['pagila']}/{database}"


def local_egress() -> EgressConfig:
    """Loopback only, where the compose databases listen, on Pagila's port, without TLS."""
    return EgressConfig(
        allow_cidrs=("127.0.0.1/32",),
        allowed_ports=(load_settings().ports["pagila"],),
        require_tls=False,
    )
