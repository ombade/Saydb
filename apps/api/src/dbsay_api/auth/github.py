"""GitHub's OAuth web flow, behind a protocol so tests never reach GitHub."""

from typing import Protocol
from urllib.parse import urlencode

import httpx
from dbsay.errors import DbSayError
from pydantic import BaseModel, ValidationError

AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
TOKEN_URL = "https://github.com/login/oauth/access_token"  # noqa: S105 - a URL, not a secret
USER_URL = "https://api.github.com/user"
TIMEOUT_S = 10


class GitHubUser(BaseModel):
    """`id` is GitHub's number for the account; the login can change, the id can't."""

    id: int
    login: str
    name: str | None = None
    email: str | None = None


class SignInFailed(DbSayError):
    """GitHub refused the code or couldn't be reached. Start the sign-in again."""

    code = "sign_in_failed"


class GitHubOAuth(Protocol):
    def authorize_url(self, state: str) -> str:
        """Where to send the browser to ask the person for access."""
        ...

    def exchange(self, code: str) -> GitHubUser:
        """Trade the callback's code for the person's account. Raises SignInFailed."""
        ...


class HttpGitHub:
    """The real flow. Asks for no scopes: only the public profile is needed."""

    def __init__(self, client_id: str, client_secret: str, redirect_uri: str) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._redirect_uri = redirect_uri

    def __repr__(self) -> str:
        return f"HttpGitHub(client_id={self._client_id!r})"

    def authorize_url(self, state: str) -> str:
        query = {"client_id": self._client_id, "redirect_uri": self._redirect_uri, "state": state}
        return f"{AUTHORIZE_URL}?{urlencode(query)}"

    def exchange(self, code: str) -> GitHubUser:
        try:
            with httpx.Client(timeout=TIMEOUT_S) as client:
                token = client.post(
                    TOKEN_URL,
                    headers={"accept": "application/json"},
                    data={
                        "client_id": self._client_id,
                        "client_secret": self._client_secret,
                        "code": code,
                        "redirect_uri": self._redirect_uri,
                    },
                ).json()
                access = token.get("access_token")
                if not access:
                    raise SignInFailed("GitHub didn't accept the sign-in; start again")
                profile = client.get(
                    USER_URL,
                    headers={"authorization": f"Bearer {access}", "accept": "application/json"},
                )
                profile.raise_for_status()
                return GitHubUser.model_validate(profile.json())
        except (httpx.HTTPError, ValueError, ValidationError) as error:
            raise SignInFailed("GitHub couldn't be reached to finish the sign-in") from error
