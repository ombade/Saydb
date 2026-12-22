from datetime import UTC, datetime, timedelta

import jwt
import pytest
from dbsay_api.auth.tokens import Claims, Unauthenticated, issue, verify

SECRET = "s" * 32
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
CLAIMS = Claims(sub="u1", tenant_id="t1", role="analyst")


def test_a_token_round_trips():
    token = issue(CLAIMS, SECRET, NOW, timedelta(hours=1))

    assert verify(token, SECRET, NOW + timedelta(minutes=59)) == CLAIMS


def test_an_expired_token_is_refused():
    token = issue(CLAIMS, SECRET, NOW, timedelta(hours=1))

    with pytest.raises(Unauthenticated, match="expired"):
        verify(token, SECRET, NOW + timedelta(hours=1))


def test_a_token_signed_with_another_secret_is_refused():
    token = issue(CLAIMS, "x" * 32, NOW, timedelta(hours=1))

    with pytest.raises(Unauthenticated, match="not valid"):
        verify(token, SECRET, NOW)


def test_an_unsigned_token_is_refused():
    payload = {**CLAIMS.model_dump(), "aud": "dbsay-api", "iat": 0, "exp": 2**40}
    token = jwt.encode(payload, key=None, algorithm="none")  # type: ignore[arg-type]

    with pytest.raises(Unauthenticated):
        verify(token, SECRET, NOW)


def test_a_token_for_another_audience_is_refused():
    payload = {**CLAIMS.model_dump(), "aud": "other", "iat": 0, "exp": 2**40}

    with pytest.raises(Unauthenticated):
        verify(jwt.encode(payload, SECRET, algorithm="HS256"), SECRET, NOW)


def test_a_token_with_a_made_up_role_is_refused():
    payload = {
        "sub": "u1",
        "tenant_id": "t1",
        "role": "owner",
        "aud": "dbsay-api",
        "iat": 0,
        "exp": 2**40,
    }

    with pytest.raises(Unauthenticated):
        verify(jwt.encode(payload, SECRET, algorithm="HS256"), SECRET, NOW)


@pytest.mark.parametrize("token", ["", "not.a.token", "a.b"])
def test_garbage_is_refused(token: str):
    with pytest.raises(Unauthenticated):
        verify(token, SECRET, NOW)
