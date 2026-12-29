"""The MongoDB side of the egress guard, with fake DNS. No test here opens a connection."""

from collections.abc import Mapping
from typing import Any

import pytest
from dbsay.config import EgressConfig
from dbsay.errors import ConnectionFailed, EgressBlocked
from dbsay.security import egress_mongodb
from dbsay.security.egress_mongodb import (
    MongoTarget,
    PinnedServer,
    SrvAnswer,
    open_mongodb,
    resolve_and_check_mongodb,
)
from dns.resolver import NXDOMAIN, NoAnswer

pytestmark = pytest.mark.unit

PUBLIC = "93.184.215.14"
ALSO_PUBLIC = "93.184.215.15"
OPEN = EgressConfig(require_tls=False)


def dns(answers: Mapping[str, list[str]]):
    return lambda host, port: answers[host]


def everything_is(address: str):
    return lambda host, port: [address]


def no_srv(host: str) -> SrvAnswer:
    raise AssertionError("an ordinary connection string must not look up SRV records")


def check(dsn: str, address: str = PUBLIC, config: EgressConfig = OPEN) -> MongoTarget:
    return resolve_and_check_mongodb(dsn, config, everything_is(address), no_srv)


def test_every_server_is_pinned():
    target = resolve_and_check_mongodb(
        "mongodb://app:p%40ss@a.example.com,b.example.com:27017/shop?authSource=admin&w=majority",
        EgressConfig(),
        dns({"a.example.com": [PUBLIC], "b.example.com": [ALSO_PUBLIC]}),
        no_srv,
    )
    assert target == MongoTarget(
        servers=(
            PinnedServer("a.example.com", PUBLIC, 27017),
            PinnedServer("b.example.com", ALSO_PUBLIC, 27017),
        ),
        user="app",
        password="p@ss",  # noqa: S106
        database="shop",
        auth_source="admin",
        tls=True,
    )
    assert "p@ss" not in repr(target)


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "10.0.0.5", "172.16.0.5", "192.168.1.1", "169.254.169.254", "100.64.0.1", "::1"],
)
def test_one_private_server_blocks_the_string(address: str):
    answers = dns({"good.example.com": [PUBLIC], "bad.example.com": [address]})
    with pytest.raises(EgressBlocked, match=r"bad\.example\.com is not on the public") as caught:
        resolve_and_check_mongodb(
            "mongodb://a:b@good.example.com,bad.example.com/x", OPEN, answers, no_srv
        )
    assert address not in caught.value.message


def srv_check(servers: list[tuple[str, int]], answers: Mapping[str, list[str]], options: str = ""):
    return resolve_and_check_mongodb(
        "mongodb+srv://app:secret@shop.abc12.example.net/shop",
        EgressConfig(),
        dns(answers),
        lambda host: SrvAnswer(tuple(servers), options),
    )


def test_srv_servers_are_pinned_and_use_tls():
    names = ["shop-0.abc12.example.net", "shop-1.abc12.example.net"]
    target = srv_check(
        [(name, 27017) for name in names],
        {names[0]: [PUBLIC], names[1]: [ALSO_PUBLIC]},
        "authSource=admin&replicaSet=atlas-1",
    )
    assert [server.ip for server in target.servers] == [PUBLIC, ALSO_PUBLIC]
    assert (target.auth_source, target.tls) == ("admin", True)


def test_srv_record_that_points_at_a_private_address_is_blocked():
    servers = [("ok.abc12.example.net", 27017), ("sneaky.abc12.example.net", 27017)]
    with pytest.raises(EgressBlocked, match="sneaky"):
        srv_check(servers, {servers[0][0]: [PUBLIC], servers[1][0]: ["10.0.0.5"]})


def test_srv_record_that_names_a_port_or_another_domain_is_blocked():
    with pytest.raises(EgressBlocked, match="port 22 "):
        srv_check([("ok.abc12.example.net", 22)], {"ok.abc12.example.net": [PUBLIC]})
    for host in ("evil.example.org", "evilabc12.example.net"):
        with pytest.raises(EgressBlocked, match="outside its own domain"):
            srv_check([(host, 27017)], {host: [PUBLIC]})


def test_srv_txt_record_cannot_add_other_options():
    with pytest.raises(EgressBlocked, match="tlsInsecure"):
        srv_check(
            [("ok.abc12.example.net", 27017)],
            {"ok.abc12.example.net": [PUBLIC]},
            "tlsInsecure=true",
        )


def test_srv_without_servers_is_a_connection_failure():
    with pytest.raises(ConnectionFailed, match="lists no MongoDB servers"):
        srv_check([], {})


@pytest.mark.parametrize(
    "dsn",
    [
        "mongodb://a:b@%2Ftmp%2Fmongodb-27017.sock/x",
        "mongodb://a:b@/x",
        "mongodb://a:b@h.example.com,,g.example.com/x",
        "mongodb://a:b@h.example.com:99999/x",
        "mongodb://a:b@h.example.com:0/x",
        "mongodb://a:b@[fe80::1%25eth0]/x",
        "mongodb+srv://a:b@h.example.com:27017/x",
        "mongodb+srv://a:b@h.example.com,g.example.com/x",
        "mongodb+srv://a:b@localhost/x",
        "postgresql://a:b@h.example.com/x",
        "",
    ],
)
def test_malformed_strings_are_blocked(dsn: str):
    with pytest.raises(EgressBlocked):
        check(dsn)


@pytest.mark.parametrize(
    "option",
    [
        "tlsAllowInvalidCertificates=true",
        "tlsInsecure=true",
        "tlsCAFile=/etc/passwd",
        "proxyHost=10.0.0.5",
        "loadBalanced=true",
        "authMechanism=MONGODB-AWS",
        "authMechanism=MONGODB-OIDC",
        "authMechanism=GSSAPI",
        "authMechanismProperties=ENVIRONMENT:gcp",
        "srvServiceName=x",
    ],
)
def test_options_that_reach_elsewhere_or_weaken_tls_are_blocked(option: str):
    with pytest.raises(EgressBlocked):
        check(f"mongodb://a:b@h.example.com/x?{option}")


def test_tls_cannot_be_turned_off_by_the_string():
    dsn = "mongodb://a:b@h.example.com/x?tls=false"
    assert check(dsn, config=EgressConfig()).tls
    assert not check(dsn).tls
    assert check("mongodb://a:b@h.example.com/x?ssl=true").tls


def test_login_database_defaults_to_the_named_one():
    assert check("mongodb://a:b@h.example.com/shop").auth_source == "shop"
    assert check("mongodb://a:b@h.example.com").auth_source == "admin"


# Choosing a server


class FakeClient:
    def __init__(self, ip: str) -> None:
        self.ip = ip
        self.closed = False

    def close(self) -> None:
        self.closed = True


class Servers:
    """Stands in for _connect: says each server's role, and remembers what was opened."""

    def __init__(self, roles: Mapping[str, dict[str, Any] | None]) -> None:
        self.roles = roles
        self.opened: list[FakeClient] = []

    def __call__(self, server: PinnedServer, target: MongoTarget, config: EgressConfig):
        role = self.roles[server.host]
        if role is None:
            raise ConnectionFailed(f"could not connect to {server.host}")
        self.opened.append(FakeClient(server.ip))
        return self.opened[-1], role


PRIMARY = {"isWritablePrimary": True}
SECONDARY = {"secondary": True, "primary": "p.example.com:27017"}
ROUTER = {"isWritablePrimary": True, "msg": "isdbgrid"}


@pytest.mark.parametrize(
    ("roles", "use", "expected"),
    [
        ({"a.example.com": PRIMARY, "b.example.com": SECONDARY}, "read", "b.example.com"),
        ({"a.example.com": PRIMARY, "b.example.com": SECONDARY}, "write", "a.example.com"),
        ({"a.example.com": SECONDARY, "b.example.com": PRIMARY}, "write", "b.example.com"),
        ({"a.example.com": PRIMARY}, "read", "a.example.com"),
        ({"a.example.com": None, "b.example.com": PRIMARY}, "read", "b.example.com"),
        ({"a.example.com": {}, "b.example.com": PRIMARY}, "read", "b.example.com"),
        ({"a.example.com": ROUTER, "b.example.com": ROUTER}, "read", "a.example.com"),
        ({"a.example.com": SECONDARY, "p.example.com": PRIMARY}, "write", "p.example.com"),
    ],
)
def test_reads_prefer_a_secondary_and_writes_need_the_primary(
    monkeypatch: pytest.MonkeyPatch, roles: dict[str, Any], use: Any, expected: str
):
    ips = {name: f"93.184.215.{number}" for number, name in enumerate(roles, start=1)}
    servers = Servers(roles)
    monkeypatch.setattr(egress_mongodb, "_connect", servers)
    resolver = dns({name: [ip] for name, ip in ips.items()})
    # p.example.com is never in the string: only the secondary names it.
    named = ",".join(name for name in roles if name != "p.example.com")
    target = resolve_and_check_mongodb(f"mongodb://a:b@{named}/x", OPEN, resolver, no_srv)
    client: Any = open_mongodb(target, OPEN, use, resolver)
    assert client.ip == ips[expected]
    assert [each for each in servers.opened if not each.closed] == [client]


def test_a_primary_the_servers_name_is_checked_too(monkeypatch: pytest.MonkeyPatch):
    servers = Servers({"a.example.com": SECONDARY, "p.example.com": PRIMARY})
    monkeypatch.setattr(egress_mongodb, "_connect", servers)
    resolver = dns({"a.example.com": [PUBLIC], "p.example.com": ["10.0.0.5"]})
    target = resolve_and_check_mongodb("mongodb://a:b@a.example.com/x", OPEN, resolver, no_srv)
    with pytest.raises(EgressBlocked):
        open_mongodb(target, OPEN, "write", resolver)
    assert [client.ip for client in servers.opened] == [PUBLIC]


def test_no_usable_server_reports_the_first_failure(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(egress_mongodb, "_connect", Servers({"a.example.com": None}))
    with pytest.raises(ConnectionFailed, match=r"could not connect to a\.example\.com"):
        open_mongodb(check("mongodb://a:b@a.example.com/x"), OPEN)


# DNS


class Record:
    def __init__(self, **fields: Any) -> None:
        self.__dict__.update(fields)


def test_srv_lookup_reads_servers_and_options(monkeypatch: pytest.MonkeyPatch):
    records = {
        ("_mongodb._tcp.shop.example.net", "SRV"): [Record(target="a.example.net.", port=27017)],
        ("shop.example.net", "TXT"): [Record(strings=(b"authSource=", b"admin"))],
    }
    monkeypatch.setattr("dns.resolver.resolve", lambda name, kind, lifetime: records[name, kind])
    answer = egress_mongodb.resolve_srv("shop.example.net")
    assert answer == SrvAnswer((("a.example.net", 27017),), "authSource=admin")


def test_srv_lookup_without_a_txt_record(monkeypatch: pytest.MonkeyPatch):
    def lookup(name: str, kind: str, lifetime: float) -> list[Record]:
        if kind == "TXT":
            raise NoAnswer
        return [Record(target="a.example.net.", port=27017)]

    monkeypatch.setattr("dns.resolver.resolve", lookup)
    assert egress_mongodb.resolve_srv("shop.example.net").options == ""


def test_unknown_srv_name_is_a_connection_failure(monkeypatch: pytest.MonkeyPatch):
    def lookup(name: str, kind: str, lifetime: float) -> list[Record]:
        raise NXDOMAIN

    monkeypatch.setattr("dns.resolver.resolve", lookup)
    with pytest.raises(ConnectionFailed, match="lists no MongoDB servers in DNS"):
        egress_mongodb.resolve_srv("shop.example.net")
