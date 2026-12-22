"""What the routes depend on, built once per app and kept on `app.state.services`."""

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from dbsay.config import LLMConfig
from dbsay.embeddings.base import Embedder
from dbsay.llm.base import LLMClient
from dbsay.security.crypto import KeyProvider
from fastapi import Request
from sqlalchemy import Engine

from dbsay_api.auth.github import GitHubOAuth
from dbsay_api.databases import DatabaseOpener
from dbsay_api.limits import MemoryBuckets, TokenBuckets
from dbsay_api.settings import ApiSettings
from dbsay_api.worker.jobs import JobRunners


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Services:
    """Tests build their own, with a fake GitHub, a test key and a frozen clock."""

    settings: ApiSettings
    engine: Engine | None = None
    github: GitHubOAuth | None = None
    keys: KeyProvider | None = None
    databases: DatabaseOpener | None = None
    jobs: JobRunners | None = None
    embedder: Embedder | None = None  # must be the one ingestion uses, or searches miss
    llm: LLMClient | None = None  # without one, no questions and no table descriptions
    llm_config: LLMConfig | None = None  # the model names `llm` is called with
    clock: Callable[[], datetime] = field(default=utc_now)
    buckets: TokenBuckets = field(default_factory=lambda: MemoryBuckets(time.monotonic))


def services(request: Request) -> Services:
    """FastAPI dependency: the app's services."""
    found = request.app.state.services
    assert isinstance(found, Services)  # noqa: S101 - set by create_app
    return found
