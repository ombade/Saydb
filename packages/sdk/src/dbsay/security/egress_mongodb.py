"""The egress guard for MongoDB (LLD 12.1): check every server, and connect only to those.

A MongoDB connection string can name several servers, or one DNS name that lists them, and the
driver then asks those servers for more and connects to what they answer. None of that would be
checked. So the driver never gets the connection string: each server is resolved and checked here,
and the driver gets one address at a time with `directConnection`, which turns discovery off.
"""

import re
import socket
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, cast
from urllib.parse import parse_qsl, unquote

import certifi

from dbsay.config import EgressConfig
from dbsay.errors import ConfigError, ConnectionFailed, DbSayError, EgressBlocked
from dbsay.security.egress import HOST_NAME, Resolver, checked_address, resolve

if TYPE_CHECKING:
    from pymongo import MongoClient

    Client = MongoClient[dict[str, Any]]

SCHEMES = ("mongodb://", "mongodb+srv://")
DEFAULT_PORT = 27017
MAX_SERVERS = 50  # the largest replica set MongoDB allows
MISSING_PACKAGE = "MongoDB needs an extra package"
INSTALL = "pip install 'dbsay[mongodb]'"

# Anything else is refused: several options open connections of their own (proxyHost, the AWS and
# OIDC logins) or weaken TLS. Those marked False are accepted because providers put them in the
# strings they hand out, but they change nothing here.
PARAMETERS = {
    "authsource": True,
    "authmechanism": True,
    "tls": True,
    "ssl": True,
    "replicaset": False,
    "directconnection": False,
    "retrywrites": False,
    "retryreads": False,
    "w": False,
    "readpreference": False,
    "appname": False,
    "compressors": False,
    "maxpoolsize": False,
    "connecttimeoutms": False,
    "serverselectiontimeoutms": False,
}
PASSWORD_LOGINS = {"SCRAM-SHA-1", "SCRAM-SHA-256"}
SERVER = re.compile(r"(?:\[(?P<ipv6>[0-9A-Fa-f:.]+)\]|(?P<name>[^:\[\]]+))(?::(?P<port>\d{1,5}))?")

Server = tuple[str, int]


@dataclass(frozen=True)
class SrvAnswer:
    """What DNS says about a mongodb+srv name: the servers, and the TXT record's options."""

    servers: tuple[Server, ...]
    options: str = ""


SrvResolver = Callable[[str], SrvAnswer]


@dataclass(frozen=True)
class PinnedServer:
    """Connect to `ip`; `host` is only for verifying the certificate."""

    host: str
    ip: str
    port: int


@dataclass(frozen=True)
class MongoTarget:
    """A checked connection string. `database` is empty if the string names none."""

    servers: tuple[PinnedServer, ...]
    user: str
    password: str = field(repr=False)
    database: str
    auth_source: str
    tls: bool


def is_mongodb(dsn: str) -> bool:
    return dsn.lower().startswith(SCHEMES)


def resolve_srv(host: str) -> SrvAnswer:
    """Look the name up in DNS. Raises ConnectionFailed if it lists no servers."""
    try:
        from dns.exception import DNSException
        from dns.resolver import NoAnswer
        from dns.resolver import resolve as lookup
    except ImportError:
        raise ConfigError(MISSING_PACKAGE, hint=INSTALL) from None
    try:
        records = lookup(f"_mongodb._tcp.{host}", "SRV", lifetime=10)
        servers = tuple((str(each.target).rstrip("."), int(each.port)) for each in records)
        try:
            texts = [b"".join(each.strings).decode() for each in lookup(host, "TXT", lifetime=10)]
        except (NoAnswer, UnicodeDecodeError):
            texts = []
    except DNSException:
        raise ConnectionFailed(f"the host {host} lists no MongoDB servers in DNS") from None
    return SrvAnswer(servers, "&".join(texts))


def resolve_and_check_mongodb(
    dsn: str,
    config: EgressConfig,
    resolver: Resolver = resolve,
    srv: SrvResolver = resolve_srv,
) -> MongoTarget:
    """Parse the connection string, find its servers, and check every address of every one.

    Raises EgressBlocked, or ConnectionFailed if a host doesn't resolve. No message contains the
    password or the addresses found.
    """
    scheme, _, rest = dsn.partition("://")
    is_srv = scheme.lower() == "mongodb+srv"
    if not is_mongodb(dsn):
        raise EgressBlocked("the connection string must start with mongodb:// or mongodb+srv://")
    user, password, hosts, database, query = _split(rest)
    given = _options(query)

    if is_srv:
        name = _srv_name(hosts)
        answer = srv(name)
        for host, _ in answer.servers:
            _check_same_domain(name, host)
        servers = answer.servers
        # The spec lets the TXT record set only these two, and the string itself wins.
        published = _options(answer.options)
        given = {key: published[key] for key in ("authsource",) if key in published} | given
    else:
        servers = tuple(_server(text) for text in hosts.split(","))
    if not servers:
        raise ConnectionFailed(f"the host {hosts} lists no MongoDB servers in DNS")
    if len(servers) > MAX_SERVERS:
        raise EgressBlocked("the connection string names too many servers")

    # All of them before connecting to any: one private address is enough to refuse the string.
    pinned = tuple(_pin(server, config, resolver) for server in servers)
    asked_for_tls = given.get("tls", given.get("ssl", "true" if is_srv else "false"))
    database = unquote(database)
    return MongoTarget(
        servers=pinned,
        user=unquote(user),
        password=unquote(password),
        database=database,
        auth_source=given.get("authsource") or database or "admin",
        tls=config.require_tls or asked_for_tls.lower() == "true",
    )


def describe_mongodb(dsn: str) -> str:
    """Where the connection string points and who logs in, without the password.

    The order of the servers doesn't matter, so the text is the same for the same replica set.
    """
    scheme, _, rest = dsn.partition("://")
    user, _, hosts, database, _ = _split(rest)
    servers = ",".join(sorted(hosts.lower().split(",")))
    return f"{scheme.lower()}|{servers}|{database}|{user}"


def _split(rest: str) -> tuple[str, str, str, str, str]:
    """User, password, hosts, database and options of the part after `://`, still encoded."""
    rest, _, query = rest.partition("?")
    authority, _, database = rest.partition("/")
    login, _, hosts = authority.rpartition("@")
    user, _, password = login.partition(":")
    return user, password, hosts, database, query


def _options(query: str) -> dict[str, str]:
    options = {}
    for name, value in parse_qsl(query, keep_blank_values=True):
        used = PARAMETERS.get(name.lower())
        if used is None:
            raise EgressBlocked(f"the connection parameter {name!r} is not allowed")
        if name.lower() == "authmechanism" and value.upper() not in PASSWORD_LOGINS:
            raise EgressBlocked("only logins with a user name and password are supported")
        if used:
            options[name.lower()] = value
    return options


def _server(text: str) -> Server:
    match = SERVER.fullmatch(text)
    # HOST_NAME also refuses a socket path, which the driver accepts in place of a host.
    if match is None or not (match["ipv6"] or HOST_NAME.fullmatch(match["name"])):
        raise EgressBlocked("the connection string has an invalid host or port")
    port = int(match["port"] or DEFAULT_PORT)
    if not 0 < port < 65536:
        raise EgressBlocked("the connection string has an invalid host or port")
    return match["ipv6"] or match["name"], port


def _srv_name(text: str) -> str:
    if not HOST_NAME.fullmatch(text) or "." not in text:
        raise EgressBlocked("a mongodb+srv connection string must name one host and no port")
    return text


def _check_same_domain(name: str, host: str) -> None:
    """The rule every driver has: DNS for a name may only list servers under the same domain."""
    labels = name.lower().rstrip(".").split(".")
    parent = ".".join(labels[1:] if len(labels) > 2 else labels)
    if not host.lower().endswith(f".{parent}"):
        raise EgressBlocked(f"the host {name} lists a server outside its own domain")


def _pin(server: Server, config: EgressConfig, resolver: Resolver) -> PinnedServer:
    host, port = server
    return PinnedServer(host, checked_address(host, port, config, resolver), port)


# Connecting


def open_mongodb(
    target: MongoTarget,
    config: EgressConfig,
    use: Literal["read", "write"] = "read",
    resolver: Resolver = resolve,
) -> "Client":
    """Connect to one of the checked servers, and to nothing else. The caller closes the client.

    A read goes to a secondary if there is one, so that questions don't load the primary. A write
    goes to the primary. If none of the servers in the connection string is the primary, the one
    they name is checked like the others first. Raises ConnectionFailed and EgressBlocked.
    """
    fallback: Client | None = None
    failure: DbSayError | None = None
    named: str | None = None
    for server in target.servers:
        try:
            client, hello = _connect(server, target, config)
        except ConnectionFailed as error:
            failure = failure or error
            continue
        primary = bool(hello.get("isWritablePrimary"))  # also what a router (mongos) answers
        wanted = primary if use == "write" else bool(hello.get("secondary"))
        if wanted or hello.get("msg") == "isdbgrid":
            if fallback is not None:
                fallback.close()
            return client
        if use == "read" and primary and fallback is None:
            fallback = client
            continue
        client.close()
        named = named or hello.get("primary")
    if fallback is not None:
        return fallback
    if use == "write" and named is not None:
        client, hello = _connect(_pin(_server(named), config, resolver), target, config)
        if hello.get("isWritablePrimary"):
            return client
        client.close()
    raise failure or ConnectionFailed("no server in the replica set can take this request now")


def _connect(
    server: PinnedServer, target: MongoTarget, config: EgressConfig
) -> tuple["Client", dict[str, Any]]:
    """Open one server and return what it says about its own role."""
    try:
        from pymongo import MongoClient
        from pymongo.errors import PyMongoError
    except ImportError:
        raise ConfigError(MISSING_PACKAGE, hint=INSTALL) from None
    # The driver retries a refused connection until its time is up. A closed port shows at once.
    try:
        socket.create_connection((server.ip, server.port), config.connect_timeout_s).close()
    except OSError:
        raise _failed(server, "") from None
    wait = config.connect_timeout_s * 1000
    options: dict[str, Any] = {}
    if target.user:
        options |= {"username": target.user, "password": target.password}
        options |= {"authSource": target.auth_source}
    if target.tls:
        options |= {"tls": True, "tlsCAFile": str(config.ca_file or certifi.where())}
    client: Client = MongoClient(
        host=server.ip,
        port=server.port,
        connect=False,
        directConnection=True,
        connectTimeoutMS=wait,
        serverSelectionTimeoutMS=wait,
        serverMonitoringMode="poll",
        retryReads=False,
        retryWrites=False,
        tz_aware=True,
        # Dates past the year 9999 and broken text are data too: reading them must not fail.
        datetime_conversion="DATETIME_AUTO",
        unicode_decode_error_handler="replace",
        uuidRepresentation="standard",
        appname="dbsay",
        **options,
    )
    if target.tls:
        _verify_name(client, server.host)
    try:
        return client, client.admin.command("hello")
    except PyMongoError as error:
        client.close()
        failure = _failed(server, str(error))
    raise failure


class _NamedContext:
    """The driver's TLS settings, but asking for and verifying a fixed host name."""

    def __init__(self, context: Any, host: str) -> None:  # noqa: ANN401 - ssl or PyOpenSSL
        self._context = context
        self._host = host

    def __getattr__(self, name: str) -> Any:  # noqa: ANN401 - passes everything else through
        return getattr(self._context, name)

    def wrap_socket(self, sock: socket.socket, **options: Any) -> Any:  # noqa: ANN401
        return self._context.wrap_socket(sock, **{**options, "server_hostname": self._host})


def _verify_name(client: "Client", host: str) -> None:
    """The driver has no setting for "connect here but verify that name", so replace its context.

    This is a private attribute. If a later pymongo renames it, the driver verifies the certificate
    against the IP address instead, which fails: it can refuse a good server, not accept a bad one.
    """
    options = cast(Any, client.options.pool_options)
    options._PoolOptions__ssl_context = _NamedContext(options._ssl_context, host)


def _failed(server: PinnedServer, text: str) -> ConnectionFailed:
    """Describe the failure without the driver's text, which names the address and the user."""
    text = text.lower()
    if "ssl" in text or "certificate" in text or "tls" in text:
        return ConnectionFailed(
            f"could not open a verified TLS connection to {server.host}",
            hint="Check that the server has TLS on and a certificate for this host name. "
            "If it uses a private CA, set ca_file.",
        )
    if "authentication" in text:
        return ConnectionFailed(f"{server.host} refused the user name or password")
    return ConnectionFailed(f"could not connect to {server.host} on port {server.port}")
