"""Stored credentials open only with the right key, in the right row, unchanged."""

import base64

import pytest
from dbsay.errors import ConfigError, DecryptionFailed
from dbsay.security.crypto import (
    MASTER_KEY_VARIABLE,
    CredentialScope,
    LocalKeyProvider,
    decrypt,
    encrypt,
    new_data_key,
)

pytestmark = pytest.mark.unit

DSN = "postgresql://reader:hunter2@db.example.com/shop"  # gitleaks:allow
SCOPE = CredentialScope("t1", "c1", "read")


def test_a_credential_survives_the_round_trip() -> None:
    key = new_data_key()
    sealed = encrypt(DSN, key, SCOPE)
    assert b"hunter2" not in sealed
    assert decrypt(sealed, key, SCOPE) == DSN


def test_the_same_credential_never_encrypts_to_the_same_bytes() -> None:
    key = new_data_key()
    assert len({encrypt(DSN, key, SCOPE)[:12] for _ in range(100)}) == 100


def test_changing_any_byte_makes_it_fail() -> None:
    key = new_data_key()
    sealed = encrypt(DSN, key, SCOPE)
    for position in range(len(sealed)):
        changed = bytearray(sealed)
        changed[position] ^= 1
        with pytest.raises(DecryptionFailed):
            decrypt(bytes(changed), key, SCOPE)


@pytest.mark.parametrize(
    "scope",
    [
        CredentialScope("t2", "c1", "read"),
        CredentialScope("t1", "c2", "read"),
        CredentialScope("t1", "c1", "write"),
    ],
)
def test_a_credential_moved_to_another_row_does_not_open(scope: CredentialScope) -> None:
    key = new_data_key()
    with pytest.raises(DecryptionFailed) as caught:
        decrypt(encrypt(DSN, key, SCOPE), key, scope)
    assert "hunter2" not in str(caught.value)


@pytest.mark.parametrize("sealed", [b"", b"short", b"x" * 12, b"x" * 27])
def test_bytes_that_are_too_short_fail_the_same_way(sealed: bytes) -> None:
    with pytest.raises(DecryptionFailed):
        decrypt(sealed, new_data_key(), SCOPE)


def test_another_data_key_does_not_open_it() -> None:
    with pytest.raises(DecryptionFailed):
        decrypt(encrypt(DSN, new_data_key(), SCOPE), new_data_key(), SCOPE)


@pytest.mark.parametrize(("tenant", "connection"), [("a|b", "c"), ("a", "b|c"), ("", "c")])
def test_ids_that_would_make_a_scope_ambiguous_are_refused(tenant: str, connection: str) -> None:
    with pytest.raises(ValueError, match="must not be empty"):
        CredentialScope(tenant, connection, "read")


def test_a_wrapped_data_key_opens_only_with_its_context_and_master_key() -> None:
    provider, data_key = LocalKeyProvider(new_data_key()), new_data_key()
    wrapped = provider.wrap(data_key, {"tenant": "t1", "use": "dsn"})
    assert data_key not in wrapped
    assert provider.unwrap(wrapped, {"use": "dsn", "tenant": "t1"}) == data_key
    with pytest.raises(DecryptionFailed):
        provider.unwrap(wrapped, {"tenant": "t2", "use": "dsn"})
    with pytest.raises(DecryptionFailed):
        LocalKeyProvider(new_data_key()).unwrap(wrapped, {"tenant": "t1", "use": "dsn"})


def test_the_master_key_comes_from_the_environment() -> None:
    key = new_data_key()
    environment = {MASTER_KEY_VARIABLE: base64.b64encode(key).decode() + "\n"}
    wrapped = LocalKeyProvider(key).wrap(b"data", {})
    assert LocalKeyProvider.from_environment(environment).unwrap(wrapped, {}) == b"data"


@pytest.mark.parametrize("value", [None, "", "not base64!", "c2hvcnQ="])
def test_a_missing_or_wrong_master_key_is_explained_but_not_repeated(value: str | None) -> None:
    environment = {} if value is None else {MASTER_KEY_VARIABLE: value}
    with pytest.raises(ConfigError) as caught:
        LocalKeyProvider.from_environment(environment)
    assert "openssl" in (caught.value.hint or "")
    if value:
        assert value not in str(caught.value)


def test_a_key_of_another_length_is_refused() -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        encrypt(DSN, b"x" * 16, SCOPE)
