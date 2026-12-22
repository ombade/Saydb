"""What each worker refuses to start with (LLD 15.1). Nothing connects: Redis.from_url is lazy."""

import os

import pytest
from dbsay.errors import ConfigError
from dbsay.security.crypto import LocalKeyProvider
from dbsay_api.settings import ApiSettings
from dbsay_api.worker.__main__ import executor_context, main, pipeline_context
from dbsay_api.worker.celery_app import make_celery
from pydantic import SecretStr
from redis import Redis

REDIS = Redis.from_url("redis://127.0.0.1:1/0")
PLATFORM = SecretStr("postgresql+psycopg://dbsay_app:x@platform:5432/platform")  # gitleaks:allow


def test_the_executor_refuses_the_platform_database():
    settings = ApiSettings(database_url=PLATFORM)

    with pytest.raises(ConfigError, match="must not have the platform database"):
        executor_context(settings, LocalKeyProvider(os.urandom(32)), REDIS)


def test_the_executor_needs_the_master_key():
    with pytest.raises(ConfigError, match="master key"):
        executor_context(ApiSettings(), None, REDIS)


def test_the_executor_gets_keys_and_egress_but_no_engine():
    settings = ApiSettings(egress_allow_cidrs=("172.30.240.0/24",), egress_require_tls=False)

    context = executor_context(settings, LocalKeyProvider(os.urandom(32)), REDIS)

    assert context.engine is None
    assert context.keys is not None
    assert context.egress.allow_cidrs == ("172.30.240.0/24",)


def test_the_pipeline_worker_needs_the_platform_database():
    with pytest.raises(ConfigError, match="platform database"):
        pipeline_context(ApiSettings(), make_celery("redis://127.0.0.1:1/0"), REDIS)


def test_an_unknown_role_prints_the_usage(capsys: pytest.CaptureFixture[str]):
    assert main(["web"]) == 2
    assert "pipeline|executor" in capsys.readouterr().err
