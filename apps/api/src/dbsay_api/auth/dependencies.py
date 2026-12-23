"""Who is calling, in which tenant, with which role; and the CSRF header check."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Annotated

from dbsay.errors import ConfigError, NotFound, PermissionDenied
from fastapi import Depends, Request
from sqlalchemy import Connection, Engine

from dbsay_api.auth.accounts import membership
from dbsay_api.auth.tokens import Role, Unauthenticated, verify
from dbsay_api.platform_db import tenant_transaction
from dbsay_api.services import Services, services

SESSION_COOKIE = "dbsay_session"
CSRF_HEADER = "x-requested-with"
CSRF_VALUE = "dbsay"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


@dataclass(frozen=True)
class Principal:
    """The caller. `role` comes from the database on every request, not from the token, so a
    removed member or a changed role takes effect at once."""

    user_id: str
    tenant_id: str
    role: Role


def require_csrf_header(request: Request) -> None:
    """Refuse a change without `X-Requested-With: dbsay` (ADR 0005).

    A cross-site form can't set the header, and a cross-site script would need a CORS
    preflight that the API refuses.
    """
    if request.method not in SAFE_METHODS and request.headers.get(CSRF_HEADER) != CSRF_VALUE:
        raise PermissionDenied(
            f"requests that change something need the header {CSRF_HEADER}: {CSRF_VALUE}"
        )


def engine_of(found: Services) -> Engine:
    if found.engine is None:
        raise ConfigError("the API has no platform database", hint="Set DBSAY_API_DATABASE_URL.")
    return found.engine


def jwt_secret(found: Services) -> str:
    if found.settings.jwt_secret is None:
        raise ConfigError("the API has no session secret", hint="Set DBSAY_API_JWT_SECRET.")
    return found.settings.jwt_secret.get_secret_value()


def _token(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    cookie = request.cookies.get(SESSION_COOKIE)
    if cookie:
        return cookie
    raise Unauthenticated("sign in first")


def current_principal(request: Request, found: Annotated[Services, Depends(services)]) -> Principal:
    """The signed-in caller, with their current role in the token's tenant."""
    claims = verify(_token(request), jwt_secret(found), found.clock())
    try:
        member = membership(engine_of(found), claims.sub, claims.tenant_id)
    except NotFound as error:
        raise Unauthenticated("you are no longer a member of that workspace") from error
    return Principal(user_id=claims.sub, tenant_id=claims.tenant_id, role=member.role)


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]


def require_role(*roles: Role) -> Callable[[Principal], Principal]:
    """A dependency that lets only these roles through: `Depends(require_role("admin"))`."""

    def check(principal: CurrentPrincipal) -> Principal:
        if principal.role not in roles:
            raise PermissionDenied(f"this needs the {' or '.join(roles)} role")
        return principal

    return check


def tenant_connection(
    principal: CurrentPrincipal, found: Annotated[Services, Depends(services)]
) -> Iterator[Connection]:
    """One transaction per request, in which row-level security sees only the caller's tenant."""
    with tenant_transaction(engine_of(found), principal.tenant_id, principal.user_id) as connection:
        yield connection
