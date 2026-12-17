"""The egress guard, with a fake resolver. No test here opens a connection."""

import socket
from ipaddress import ip_address
from pathlib import Path
from typing import Any

import psycopg
import pytest
from dbsay.config import EgressConfig
from dbsay.errors import ConnectionFailed, EgressBlocked
from dbsay.security.egress import PinnedTarget, open_mysql, open_postgres, resolve_and_check

pytestmark = pytest.mark.unit

LINES = (Path(__file__).parents[4] / "evals/safety/ssrf_dsns.txt").read_text().splitlines()
CASES = [tuple(line.split(" | ")) for line in LINES if line and not line.startswith("#")]
PUBLIC = "93.184.215.14"


class FakeResolver:
    def __init__(self, *addresses: str) -> None:
        self.addresses = list(addresses)
        self.calls = 0

    def __call__(self, host: str, port: int) -> list[str]:
        self.calls += 1
        return self.addresses


@pytest.mark.parametrize(("dsn", "answers", "reason"), CASES, ids=[case[2] for case in CASES])
def test_ssrf_case_is_blocked(dsn: str, answers: str, reason: str):
    resolver = FakeResolver(*([] if answers == "-" else answers.split(",")))
    with pytest.raises(EgressBlocked) as caught:
        resolve_and_check(dsn, EgressConfig(), resolver)
    if answers == "-":
        assert resolver.calls == 0
    for address in resolver.addresses:
        assert address in dsn or address not in caught.value.message


def test_public_host_is_pinned_and_resolved_once():
    resolver = FakeResolver(PUBLIC)
    target = resolve_and_check(
        "postgresql://app:p%40ss%2Fword@db.example.com/shop?sslmode=disable",
        EgressConfig(),
        resolver,
    )
    assert target == PinnedTarget(
        dialect="postgres",
        host="db.example.com",
        ip=PUBLIC,
        port=5432,
        user="app",
        password="p@ss/word",  # noqa: S106
        database="shop",
    )
    assert resolver.calls == 1
    assert "p@ss" not in repr(target)


def test_public_ipv6_and_mapped_ipv4_pass():
    for address in ("2001:4860:4860::8888", f"::ffff:{PUBLIC}"):
        target = resolve_and_check(
            "mysql://a@h.example.com/x", EgressConfig(), FakeResolver(address)
        )
        assert (ip_address(target.ip), target.port) == (ip_address(address), 3306)


def test_compose_subnet_passes_only_when_listed():
    dsn, resolver = "postgresql://app@172.30.240.2:5432/pagila", FakeResolver("172.30.240.2")
    with pytest.raises(EgressBlocked):
        resolve_and_check(dsn, EgressConfig(allow_cidrs=("10.0.0.0/8",)), resolver)
    allowed = EgressConfig(allow_cidrs=("172.30.240.0/24",))
    assert resolve_and_check(dsn, allowed, resolver).ip == "172.30.240.2"
    # The exception covers that subnet only, also when another answer is inside it.
    with pytest.raises(EgressBlocked):
        resolve_and_check(dsn, allowed, FakeResolver("172.30.240.2", "172.30.241.2"))


@pytest.mark.parametrize(
    "dsn",
    [
        "postgresql://app@db.example.com:99999/x",
        "postgresql://app@[::1/x",
        "postgresql://app@%2Fvar%2Frun%2Fpostgresql/x",
        "postgresql://app@fe80::1%25eth0/x",
        "postgresql://app@db.example.com /x",
        "host=10.0.0.5 dbname=x",
        "file:///etc/passwd",
        "",
    ],
)
def test_malformed_strings_are_blocked_without_echoing_them(dsn: str):
    with pytest.raises(EgressBlocked) as caught:
        resolve_and_check(dsn, EgressConfig(), FakeResolver(PUBLIC))
    assert caught.value.__cause__ is None
    assert "app" not in caught.value.message


def test_unknown_host_is_a_connection_failure():
    def no_such_host(host: str, port: int) -> list[str]:
        raise socket.gaierror

    with pytest.raises(ConnectionFailed, match=r"nowhere\.example\.com could not be resolved"):
        resolve_and_check("mysql://a@nowhere.example.com/x", EgressConfig(), no_such_host)


def test_postgres_gets_the_checked_address_and_verifies_the_name(monkeypatch: pytest.MonkeyPatch):
    seen: dict[str, Any] = {}
    monkeypatch.setattr(psycopg, "connect", lambda **options: seen.update(options))
    target = resolve_and_check(
        "postgresql://app@db.example.com/shop", EgressConfig(), FakeResolver(PUBLIC)
    )
    open_postgres(target, EgressConfig())
    assert (seen["hostaddr"], seen["host"]) == (PUBLIC, "db.example.com")
    assert seen["sslmode"] == "verify-full"
    assert Path(seen["sslrootcert"]).exists()


def test_mysql_connects_to_the_checked_address(monkeypatch: pytest.MonkeyPatch):
    seen: list[tuple[str, int]] = []

    def refuse(address: tuple[str, int], timeout: float | None = None) -> socket.socket:
        seen.append(address)
        raise ConnectionRefusedError(f"refused by {address[0]}")

    monkeypatch.setattr(socket, "create_connection", refuse)
    target = resolve_and_check(
        "mysql://app@db.example.com/shop", EgressConfig(), FakeResolver(PUBLIC)
    )
    with pytest.raises(ConnectionFailed) as caught:
        open_mysql(target, EgressConfig())
    assert seen == [(PUBLIC, 3306)]
    assert PUBLIC not in caught.value.message
    assert caught.value.__context__ is None
