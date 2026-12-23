"""Sign-in routes (ADR 0005)."""

import secrets
from datetime import timedelta
from typing import Annotated

from dbsay.errors import ConfigError, NotFound
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from dbsay_api.auth.accounts import Membership, membership, memberships_of, sign_in
from dbsay_api.auth.dependencies import (
    SESSION_COOKIE,
    CurrentPrincipal,
    engine_of,
    jwt_secret,
)
from dbsay_api.auth.github import GitHubOAuth, GitHubUser, SignInFailed
from dbsay_api.auth.tokens import Claims, issue
from dbsay_api.services import Services, services

STATE_COOKIE = "dbsay_oauth_state"
STATE_MINUTES = 10

Found = Annotated[Services, Depends(services)]


class MembershipOut(BaseModel):
    tenant_id: str
    tenant_name: str
    role: str


class Me(BaseModel):
    user_id: str
    tenant_id: str
    role: str
    memberships: list[MembershipOut]


class TenantChoice(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=64)


class TestLogin(BaseModel):
    github_id: int
    login: str


def _github(found: Services) -> GitHubOAuth:
    if found.github is None:
        raise ConfigError(
            "GitHub sign-in is not set up",
            hint="Set DBSAY_API_GITHUB_CLIENT_ID and DBSAY_API_GITHUB_CLIENT_SECRET.",
        )
    return found.github


def _secure(found: Services) -> bool:
    return found.settings.environment != "development"


def start_session(response: Response, found: Services, user_id: str, member: Membership) -> None:
    """Set the session cookie for `user_id` in `member`'s tenant."""
    lifetime = timedelta(minutes=found.settings.session_minutes)
    token = issue(
        Claims(sub=user_id, tenant_id=member.tenant_id, role=member.role),
        jwt_secret(found),
        found.clock(),
        lifetime,
    )
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(lifetime.total_seconds()),
        httponly=True,
        secure=_secure(found),
        samesite="lax",
        path="/",
    )


def _sign_in(found: Services, person: GitHubUser, response: Response) -> Membership:
    if found.keys is None:
        raise ConfigError("the API has no master key", hint="Set DBSAY_MASTER_KEY.")
    user_id, member = sign_in(engine_of(found), found.keys, person)
    start_session(response, found, user_id, member)
    return member


def auth_router() -> APIRouter:
    router = APIRouter(prefix="/v1/auth", tags=["auth"])

    @router.get("/github/start")
    def start(found: Found) -> RedirectResponse:
        state = secrets.token_urlsafe(32)
        response = RedirectResponse(_github(found).authorize_url(state), status_code=302)
        response.set_cookie(
            STATE_COOKIE,
            state,
            max_age=STATE_MINUTES * 60,
            httponly=True,
            secure=_secure(found),
            samesite="lax",
            path="/",
        )
        return response

    @router.get("/github/callback")
    def callback(
        request: Request, found: Found, code: str = "", state: str = ""
    ) -> RedirectResponse:
        expected = request.cookies.get(STATE_COOKIE, "")
        # The state ties the callback to a sign-in this browser started; without it, someone
        # could sign a victim into the attacker's account.
        if not expected or not state or not secrets.compare_digest(expected, state):
            raise SignInFailed("the sign-in link doesn't match this browser; start again")
        if not code:
            raise SignInFailed("GitHub didn't send a code; start again")
        response = RedirectResponse("/", status_code=302)
        _sign_in(found, _github(found).exchange(code), response)
        response.delete_cookie(STATE_COOKIE, path="/")
        return response

    @router.post("/logout", status_code=204)
    def logout(response: Response) -> None:
        response.delete_cookie(SESSION_COOKIE, path="/")

    @router.post("/tenant", response_model=MembershipOut)
    def switch_tenant(
        choice: TenantChoice, principal: CurrentPrincipal, found: Found, response: Response
    ) -> MembershipOut:
        member = membership(engine_of(found), principal.user_id, choice.tenant_id)
        start_session(response, found, principal.user_id, member)
        return MembershipOut(
            tenant_id=member.tenant_id, tenant_name=member.tenant_name, role=member.role
        )

    @router.post("/test-login", response_model=MembershipOut, include_in_schema=False)
    def test_login(body: TestLogin, found: Found, response: Response) -> MembershipOut:
        settings = found.settings
        if not settings.test_login or settings.environment == "production":
            raise NotFound("not found")
        member = _sign_in(found, GitHubUser(id=body.github_id, login=body.login), response)
        return MembershipOut(
            tenant_id=member.tenant_id, tenant_name=member.tenant_name, role=member.role
        )

    return router


def me_router() -> APIRouter:
    router = APIRouter(prefix="/v1", tags=["me"])

    @router.get("/me", response_model=Me)
    def me(principal: CurrentPrincipal, found: Found) -> Me:
        memberships = memberships_of(engine_of(found), principal.user_id)
        return Me(
            user_id=principal.user_id,
            tenant_id=principal.tenant_id,
            role=principal.role,
            memberships=[
                MembershipOut(tenant_id=m.tenant_id, tenant_name=m.tenant_name, role=m.role)
                for m in memberships
            ],
        )

    return router
