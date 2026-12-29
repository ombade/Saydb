"""Liveness and readiness (LLD 15)."""

import logging
import threading
from collections.abc import Sequence
from typing import Protocol

from dbsay.embeddings.base import Embedder
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from dbsay_api.errors import error_body

logger = logging.getLogger(__name__)


class ReadinessCheck(Protocol):
    """One thing the API needs before it takes traffic: the platform database, Redis, the model."""

    name: str

    def ready(self) -> bool:
        """True when usable. Must return within a second or two and never raise."""
        ...


class DatabaseReady:
    """The platform database answers `select 1`."""

    name = "platform_db"

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def ready(self) -> bool:
        try:
            with self._engine.connect() as connection:
                connection.execute(text("select 1"))
        except SQLAlchemyError as error:
            logger.warning("platform database not ready: %s", type(error).__name__)
            return False
        return True


class RedisReady:
    """Redis answers a ping."""

    name = "redis"

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    def ready(self) -> bool:
        try:
            return bool(self._redis.ping())
        except RedisError as error:
            logger.warning("redis not ready: %s", type(error).__name__)
            return False


class ModelReady:
    """The embedding model loads and embeds. The first check loads it into the shared
    embedder, so the first question after a cold start doesn't wait for it; later checks
    are free."""

    name = "embedding_model"

    def __init__(self, embedder: Embedder) -> None:
        self._embedder = embedder
        self._loaded = False
        self._lock = threading.Lock()

    def ready(self) -> bool:
        with self._lock:
            if not self._loaded:
                try:
                    self._embedder.embed_query("ready")
                # What loading an ONNX model from disk raises: missing or bad files.
                except (OSError, ValueError, RuntimeError) as error:
                    logger.warning("embedding model not ready: %s", type(error).__name__)
                    return False
                self._loaded = True
            return True


def health_router(checks: Sequence[ReadinessCheck]) -> APIRouter:
    """`/healthz` says the process is up; `/readyz` runs every check."""
    router = APIRouter(tags=["health"])

    @router.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @router.get("/readyz", response_model=None)
    def readyz() -> dict[str, object] | JSONResponse:
        results = {check.name: "ok" if check.ready() else "failing" for check in checks}
        if all(result == "ok" for result in results.values()):
            return {"status": "ready", "checks": results}
        body = error_body("not_ready", "the API is not ready yet", {"checks": results})
        return JSONResponse(body, status_code=503)

    return router
