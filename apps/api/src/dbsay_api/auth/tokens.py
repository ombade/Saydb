"""Session tokens: HS256 JWTs carrying who the caller is and which tenant they act in."""

from datetime import datetime, timedelta
from typing import Literal

import jwt
from dbsay.errors import DbSayError
from pydantic import BaseModel, ConfigDict, ValidationError

Role = Literal["admin", "analyst"]
ALGORITHM = "HS256"
AUDIENCE = "dbsay-api"


class Unauthenticated(DbSayError):
    """No session, or one that is expired, forged or malformed. Sign in again."""

    code = "unauthenticated"


class Claims(BaseModel):
    """What a session says. The API checks the membership again on every request."""

    model_config = ConfigDict(frozen=True)

    sub: str
    tenant_id: str
    role: Role


def issue(claims: Claims, secret: str, now: datetime, lifetime: timedelta) -> str:
    """Sign a token that stops working after `lifetime`."""
    payload = {
        **claims.model_dump(),
        "aud": AUDIENCE,
        "iat": int(now.timestamp()),
        "exp": int((now + lifetime).timestamp()),
    }
    return jwt.encode(payload, secret, algorithm=ALGORITHM)


def verify(token: str, secret: str, now: datetime) -> Claims:
    """Check the signature, audience and expiry. Raises Unauthenticated, never says which failed."""
    try:
        # The algorithm is fixed: a token claiming "none" or RS256 is refused, not trusted.
        # PyJWT would check `exp` against the wall clock; it's checked below against `now`, the
        # clock the app was given, so tests with a fixed clock don't start failing an hour later.
        payload = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],
            audience=AUDIENCE,
            options={
                "require": ["exp", "iat", "sub", "aud"],
                "verify_iat": False,
                "verify_exp": False,
            },
            leeway=0,
        )
        if payload["exp"] <= now.timestamp():
            raise Unauthenticated("the session has expired; sign in again")
        return Claims.model_validate(payload)
    except (jwt.InvalidTokenError, ValidationError) as error:
        raise Unauthenticated("the session is not valid; sign in again") from error
