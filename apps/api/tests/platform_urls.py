"""Shared by the conftest and the tests, under a name no other test folder uses."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class PlatformUrls:
    """SQLAlchemy URLs for one throwaway database. Kept out of repr: they hold passwords."""

    owner: str = field(repr=False)
    app: str = field(repr=False)
    admin: str = field(repr=False)
    name: str
