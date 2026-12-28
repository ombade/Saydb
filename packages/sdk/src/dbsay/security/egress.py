"""Decide where the server may open database connections, and connect only there (LLD 12.1).

A connection string comes from a user, so it can name an internal address. The host is resolved
once, every address is checked, and the connection goes to the checked address. Resolving again
at connect time would let DNS give a different answer after the check (DNS rebinding).
"""

import re
import socket
import ssl
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv6Address, ip_address, ip_network
from typing import TYPE_CHECKING, Literal
from urllib.parse import parse_qsl, unquote, urlsplit

import certifi
import psycopg

from dbsay.config import EgressConfig
from dbsay.errors import ConfigError, ConnectionFailed, EgressBlocked

if TYPE_CHECKING:
    import pymysql

Address = IPv4Address | IPv6Address
Resolver = Callable[[str, int], list[str]]

DIALECTS: Mapping[str, Literal["postgres", "mysql"]] = {
    "postgresql": "postgres",
    "postgres": "postgres",
    "mysql": "mysql",
}
DEFAULT_PORTS = {"postgres": 5432, "mysql": 3306}
# Anything else is refused. Several parameters replace the host that was checked: host, hostaddr,
# port, service, unix_socket. The TLS ones are accepted because providers put them in the strings
# they hand out, but EgressConfig decides about TLS.
IGNORED_PARAMETERS = {"sslmode", "channel_binding", "connect_timeout", "application_name"}
HOST_NAME = re.compile(r"[A-Za-z0-9_](?:[A-Za-z0-9._-]*[A-Za-z0-9_.])?")


@dataclass(frozen=True)
class PinnedTarget:
    """A checked destination. Connect to `ip`; `host` is only for verifying the certificate."""

    dialect: Literal["postgres", "mysql"]
    host: str
    ip: str
    port: int
    user: str
    password: str = field(repr=False)
    database: str


def resolve(host: str, port: int) -> list[str]:
    """Return every address the system resolver gives for the host."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


def resolve_and_check(dsn: str, config: EgressConfig, resolver: Resolver = resolve) -> PinnedTarget:
    """Parse the connection string, resolve its host once, and check every address.

    Raises EgressBlocked, or ConnectionFailed if the host doesn't resolve. No message contains
    the password or the addresses found, which would map out the network for the caller.
    """
    try:
        parts = urlsplit(dsn)
        port = parts.port
        host = parts.hostname or ""
    except ValueError:
        # `from None`: the original error can quote parts of the connection string.
        raise EgressBlocked("the connection string has an invalid host or port") from None
    dialect = DIALECTS.get(parts.scheme)
    if dialect is None:
        raise EgressBlocked(
            "the connection string must start with postgresql://, mysql:// or mongodb://"
        )
    if not (":" in host or HOST_NAME.fullmatch(host)):
        raise EgressBlocked("the connection string must name exactly one host")
    parameters = {name for name, _ in parse_qsl(parts.query, keep_blank_values=True)}
    for name in sorted(parameters - IGNORED_PARAMETERS):
        raise EgressBlocked(f"the connection parameter {name!r} is not allowed")
    port = port or DEFAULT_PORTS[dialect]
    ip = checked_address(host, port, config, resolver)
    return PinnedTarget(
        dialect=dialect,
        host=host,
        ip=ip,
        port=port,
        user=unquote(parts.username or ""),
        password=unquote(parts.password or ""),
        database=unquote(parts.path.removeprefix("/")),
    )


def checked_address(host: str, port: int, config: EgressConfig, resolver: Resolver) -> str:
    """Resolve the host once and return an address to connect to, if all of them are allowed.

    Raises EgressBlocked, or ConnectionFailed if the host doesn't resolve.
    """
    if config.enabled and port not in config.allowed_ports:
        raise EgressBlocked(f"port {port} is not allowed")
    try:
        addresses = [ip_address(address) for address in resolver(host, port)]
    except (OSError, UnicodeError, ValueError):
        raise ConnectionFailed(f"the host {host} could not be resolved") from None
    if not addresses:
        raise ConnectionFailed(f"the host {host} could not be resolved")
    if config.enabled and not all(_permitted(address, config) for address in addresses):
        raise EgressBlocked(f"the host {host} is not on the public internet")
    return str(addresses[0])


def _permitted(address: Address, config: EgressConfig) -> bool:
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if any(address in ip_network(cidr) for cidr in config.allow_cidrs):
        return True
    # is_global is an allowlist, so it also covers ranges nobody thought to list, such as CGNAT.
    # It says yes to multicast and to NAT64, which can carry a private IPv4 address (reserved).
    old_site_local = isinstance(address, IPv6Address) and address.is_site_local
    return address.is_global and not (
        address.is_multicast or address.is_reserved or address.is_unspecified or old_site_local
    )


def open_postgres(target: PinnedTarget, config: EgressConfig) -> psycopg.Connection:
    """Connect to the checked address. With require_tls, the certificate must match the host."""
    failure = None
    try:
        return psycopg.connect(
            host=target.host,
            hostaddr=target.ip,
            port=target.port,
            user=target.user,
            password=target.password,
            dbname=target.database,
            connect_timeout=config.connect_timeout_s,
            sslmode="verify-full" if config.require_tls else "prefer",
            sslrootcert=str(config.ca_file or certifi.where()),
        )
    except psycopg.OperationalError as error:
        failure = _connection_failed(target, error)
    raise failure


def open_mysql(target: PinnedTarget, config: EgressConfig) -> "pymysql.Connection":
    """Connect to the checked address. With require_tls, the certificate must match the host.

    PyMySQL has no setting for "connect here but verify that name", so it gets a socket that is
    already connected to the checked address. It also needs a real SSLContext: given a dict
    without a CA, such as {"check_hostname": True}, it turns certificate checks off.
    """
    try:
        import pymysql
    except ImportError:
        raise ConfigError(
            "MySQL needs an extra package", hint="pip install 'dbsay[mysql]'"
        ) from None
    context = None
    if config.require_tls:
        context = ssl.create_default_context(cafile=str(config.ca_file or certifi.where()))
    connection = pymysql.connect(
        host=target.host,
        port=target.port,
        user=target.user,
        password=target.password.encode(),
        database=target.database or None,
        ssl=context,
        defer_connect=True,
    )
    failure = None
    try:
        channel = socket.create_connection(
            (target.ip, target.port), timeout=config.connect_timeout_s
        )
        connection.connect(channel)
        return connection
    except (OSError, pymysql.Error) as error:
        failure = _connection_failed(target, error)
    raise failure


def _connection_failed(target: PinnedTarget, error: Exception) -> ConnectionFailed:
    """Describe the failure without the driver's text, which names the address and the user."""
    text = str(error).lower()
    if "ssl" in text or "certificate" in text or "tls" in text:
        return ConnectionFailed(
            f"could not open a verified TLS connection to {target.host}",
            hint="Check that the server has TLS on and a certificate for this host name. "
            "If it uses a private CA, set ca_file.",
        )
    if "password" in text or "access denied" in text or "authentication" in text:
        return ConnectionFailed(f"{target.host} refused the user name or password")
    return ConnectionFailed(f"could not connect to {target.host} on port {target.port}")
