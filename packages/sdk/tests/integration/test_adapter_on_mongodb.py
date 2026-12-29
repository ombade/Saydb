"""The MongoDB adapter against the local server, through the egress guard."""

import datetime
import socket
import ssl
import threading
from functools import partial
from ipaddress import ip_address
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from dbsay.adapters.mongodb.adapter import MongoDBAdapter
from dbsay.config import EgressConfig
from dbsay.errors import ConfigError, ConnectionFailed, EgressBlocked
from dbsay.evals.local import USERS, Role, Settings, load_settings
from dbsay.security.egress_mongodb import (
    MongoTarget,
    PinnedServer,
    open_mongodb,
    resolve_and_check_mongodb,
)

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def settings() -> Settings:
    return load_settings()


def local(settings: Settings, *, require_tls: bool = False) -> EgressConfig:
    ports = (settings.ports["mongo"],)
    return EgressConfig(allow_cidrs=("127.0.0.0/8",), allowed_ports=ports, require_tls=require_tls)


def dsn(settings: Settings, role: Role = "read", password: str | None = None) -> str:
    user = "admin" if role == "admin" else USERS[role]
    secret = password or settings.passwords[role]
    address = f"127.0.0.1:{settings.ports['mongo']}"
    return f"mongodb://{user}:{secret}@{address}/shop?authSource=admin"


def adapter(settings: Settings, role: Role = "read") -> MongoDBAdapter:
    config = local(settings)
    target = resolve_and_check_mongodb(dsn(settings, role), config)
    return MongoDBAdapter(target.database, partial(open_mongodb, target, config))


def test_local_server_is_blocked_by_default(settings: Settings):
    config = EgressConfig(allowed_ports=(settings.ports["mongo"],))
    with pytest.raises(EgressBlocked):
        resolve_and_check_mongodb(dsn(settings), config)


def test_connection_info(settings: Settings):
    info = adapter(settings).check_connection()
    assert (info.dialect, info.database, info.default_schema) == ("mongodb", "shop", "shop")
    assert info.user == "dbsay_read"
    assert info.server_version.startswith("9.0.")


def test_wrong_password_is_reported_without_the_details(settings: Settings):
    config = local(settings)
    target = resolve_and_check_mongodb(dsn(settings, password="not-the-password"), config)  # noqa: S106
    with pytest.raises(ConnectionFailed, match="refused the user name or password") as caught:
        open_mongodb(target, config)
    assert "dbsay_read" not in caught.value.message
    assert caught.value.__context__ is None


def test_a_server_without_tls_is_refused_when_tls_is_required(settings: Settings):
    config = local(settings, require_tls=True).model_copy(update={"connect_timeout_s": 2})
    with pytest.raises(ConnectionFailed):
        open_mongodb(resolve_and_check_mongodb(dsn(settings), config), config)


def test_the_client_does_not_show_the_password(settings: Settings):
    config = local(settings)
    with open_mongodb(resolve_and_check_mongodb(dsn(settings), config), config) as client:
        assert settings.passwords["read"] not in repr(client)
        # The replica set calls itself mongo:27017, which the driver must not go looking for.
        assert client.nodes == {("127.0.0.1", settings.ports["mongo"])}


def test_the_database_has_to_be_named(settings: Settings):
    for name in ("", "admin"):
        with pytest.raises(ConfigError, match="name your database"):
            MongoDBAdapter(name, adapter(settings)._read)


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("read", []),
        ("write", ["has insert, remove, update on sandbox.*"]),
        ("admin", ["can read the server's logins", "on everything"]),
    ],
)
def test_privileges_of_the_real_users(settings: Settings, role: Role, expected: list[str]):
    report = adapter(settings, role).check_privileges()
    assert report.safe == (not expected)
    for text in expected:
        assert text in "\n".join(report.reasons)
    if expected:
        assert report.fix_script is not None
        assert '{ role: "read", db: "shop" }' in report.fix_script
    else:
        assert report.fix_script is None


def test_the_fix_script_role_is_safe(settings: Settings):
    """Creates the user the script describes, with a password in place of the prompt."""
    name, password = "dbsay_fix_script_test", "only-for-this-test"
    config = local(settings)
    admin = resolve_and_check_mongodb(dsn(settings, "admin"), config)
    with open_mongodb(admin, config, "write") as client:
        roles = [{"role": "read", "db": "shop"}]
        client.admin.command("createUser", name, pwd=password, roles=roles)
        try:
            target = resolve_and_check_mongodb(
                dsn(settings)
                .replace(USERS["read"], name)
                .replace(settings.passwords["read"], password),
                config,
            )
            made = MongoDBAdapter("shop", partial(open_mongodb, target, config))
            assert made.check_privileges().reasons == ()
        finally:
            client.admin.command("dropUser", name)


# TLS: the local server has none, so this is a listener with a certificate made here.


def certificate(folder: Path, name: str) -> Path:
    """A self-signed certificate for `name`, with its key, in one PEM file."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.UTC)
    made = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    file = folder / "server.pem"
    file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + made.public_bytes(serialization.Encoding.PEM)
    )
    return file


@pytest.mark.parametrize(("expected_host", "accepted"), [("db.test", True), ("other.test", False)])
def test_the_certificate_is_checked_against_the_host_name(
    tmp_path: Path, expected_host: str, accepted: bool
):
    """The driver connects to an IP address, but has to ask for and verify the real name."""
    pem = certificate(tmp_path, "db.test")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)
    asked: list[str | None] = []
    context.sni_callback = lambda _, name, __: asked.append(name)
    finished: list[bool] = []

    def serve(listener: socket.socket) -> None:
        while True:
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            try:
                with context.wrap_socket(connection, server_side=True) as secure:
                    finished.append(bool(secure.recv(16)))  # it sent a command: it trusts us
            except OSError:
                connection.close()

    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
        threading.Thread(target=serve, args=(listener,), daemon=True).start()
        target = MongoTarget(
            servers=(PinnedServer(expected_host, str(ip_address("127.0.0.1")), port),),
            user="",
            password="",
            database="shop",
            auth_source="admin",
            tls=True,
        )
        config = EgressConfig(ca_file=pem, connect_timeout_s=2)
        with pytest.raises(ConnectionFailed) as caught:
            open_mongodb(target, config)
        listener.shutdown(socket.SHUT_RDWR)
    assert set(asked) == {expected_host}
    assert any(finished) == accepted
    assert ("verified TLS" in caught.value.message) == (not accepted)
