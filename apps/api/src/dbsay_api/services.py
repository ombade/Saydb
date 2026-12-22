"""What the routes depend on, built once per app and kept on `app.state.services`."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from dbsay.security.crypto import KeyProvider
from fastapi import Request
from sqlalchemy import Engine

from dbsay_api.auth.github import GitHubOAuth
from dbsay_api.databases import DatabaseOpener
from dbsay_api.settings import ApiSettings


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
    clock: Callable[[], datetime] = field(default=utc_now)


def services(request: Request) -> Services:
    """FastAPI dependency: the app's services."""
    found = request.app.state.services
    assert isinstance(found, Services)  # noqa: S101 - set by create_app
    return found
