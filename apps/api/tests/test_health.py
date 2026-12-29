"""The readiness checks `/readyz` runs, without the compose services: each one says failing
instead of raising when its part is missing."""

import numpy as np
from dbsay.embeddings.base import Vectors
from dbsay.embeddings.fake import FakeEmbedder
from dbsay_api.app import create_app, readiness_of
from dbsay_api.health import DatabaseReady, ModelReady, RedisReady
from dbsay_api.services import Services
from dbsay_api.settings import ApiSettings
from fastapi.testclient import TestClient
from pydantic import SecretStr
from redis import Redis
from sqlalchemy import create_engine

SECRET = SecretStr("k" * 40)


class BrokenModel(FakeEmbedder):
    """Fails like a model whose files are missing, `failures` times."""

    def __init__(self, failures: int) -> None:
        super().__init__()
        self.failures = failures
        self.calls = 0

    def embed_query(self, text: str) -> Vectors:
        self.calls += 1
        if self.calls <= self.failures:
            raise OSError("model.onnx not found")
        return np.zeros(8, dtype=np.float32)


def test_a_database_that_answers_is_ready():
    assert DatabaseReady(create_engine("sqlite://")).ready()


def test_a_database_that_can_not_be_reached_is_failing():
    engine = create_engine("postgresql+psycopg://nobody:pw@127.0.0.1:9/none")

    assert not DatabaseReady(engine).ready()


def test_redis_that_can_not_be_reached_is_failing():
    redis = Redis(host="127.0.0.1", port=9, socket_connect_timeout=1, socket_timeout=1)

    assert not RedisReady(redis).ready()


def test_the_model_is_loaded_once_and_a_failure_is_tried_again():
    model = BrokenModel(failures=1)
    check = ModelReady(model)

    assert not check.ready()
    assert check.ready()
    assert check.ready()
    assert model.calls == 2


def test_the_checks_follow_what_the_process_was_set_up_with():
    bare = Services(settings=ApiSettings(jwt_secret=SECRET))
    full = Services(
        settings=ApiSettings(jwt_secret=SECRET, redis_url=SecretStr("redis://127.0.0.1:9/0")),
        engine=create_engine("sqlite://"),
        embedder=FakeEmbedder(),
    )

    assert readiness_of(bare) == []
    assert [check.name for check in readiness_of(full)] == [
        "platform_db",
        "redis",
        "embedding_model",
    ]


def test_readyz_runs_the_checks_of_the_services():
    services = Services(
        settings=ApiSettings(jwt_secret=SECRET),
        engine=create_engine("postgresql+psycopg://nobody:pw@127.0.0.1:9/none"),
        embedder=FakeEmbedder(),
    )

    response = TestClient(create_app(services=services)).get("/readyz")

    assert response.status_code == 503
    assert response.json()["error"]["details"]["checks"] == {
        "platform_db": "failing",
        "embedding_model": "ok",
    }
