"""Open real connections through the egress guard.

The local MySQL offers TLS with a self-signed certificate and the local Postgres offers none, so
with require_tls both have to be refused.
"""

import pytest
from dbsay.config import EgressConfig
from dbsay.errors import ConnectionFailed, EgressBlocked
from dbsay.evals.local import Settings, load_settings
from dbsay.security.egress import open_mysql, open_postgres, resolve_and_check

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def settings() -> Settings:
    return load_settings()


def local_config(settings: Settings, *, require_tls: bool) -> EgressConfig:
    return EgressConfig(
        allow_cidrs=("127.0.0.0/8",),
        allowed_ports=tuple(settings.ports.values()),
        require_tls=require_tls,
    )


def dsn(settings: Settings, scheme: str, database: str, password: str | None = None) -> str:
    port = settings.ports["sakila" if scheme == "mysql" else "pagila"]
    secret = password or settings.passwords["read"]
    return f"{scheme}://dbsay_read:{secret}@127.0.0.1:{port}/{database}"


def test_local_database_is_blocked_by_default(settings: Settings):
    config = EgressConfig(allowed_ports=tuple(settings.ports.values()))
    with pytest.raises(EgressBlocked):
        resolve_and_check(dsn(settings, "postgresql", "pagila"), config)


def test_connects_when_the_address_is_allowed(settings: Settings):
    config = local_config(settings, require_tls=False)
    target = resolve_and_check(dsn(settings, "postgresql", "pagila"), config)
    with open_postgres(target, config) as postgres:
        assert postgres.execute("select current_user").fetchone() == ("dbsay_read",)
    target = resolve_and_check(dsn(settings, "mysql", "sakila"), config)
    with open_mysql(target, config) as mysql, mysql.cursor() as cursor:
        cursor.execute("select count(*) from rental")
        assert cursor.fetchone() == (16044,)


def test_tls_that_cannot_be_verified_is_refused(settings: Settings):
    config = local_config(settings, require_tls=True)
    with pytest.raises(ConnectionFailed, match="verified TLS connection"):
        open_postgres(resolve_and_check(dsn(settings, "postgresql", "pagila"), config), config)
    with pytest.raises(ConnectionFailed, match="verified TLS connection"):
        open_mysql(resolve_and_check(dsn(settings, "mysql", "sakila"), config), config)


def test_wrong_password_is_reported_without_the_details(settings: Settings):
    config = local_config(settings, require_tls=False)
    for scheme, database, connect in (
        ("postgresql", "pagila", open_postgres),
        ("mysql", "sakila", open_mysql),
    ):
        target = resolve_and_check(dsn(settings, scheme, database, "not-the-password"), config)
        with pytest.raises(ConnectionFailed, match="refused the user name or password") as caught:
            connect(target, config)
        assert "dbsay_read" not in caught.value.message
        assert caught.value.__context__ is None
