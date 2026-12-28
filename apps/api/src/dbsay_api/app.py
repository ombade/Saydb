"""The app factory."""

import os
import time
from collections.abc import Sequence

from dbsay.config import LLMConfig
from dbsay.embeddings.base import Embedder
from dbsay.llm import LLMClient, OpenAICompatClient
from dbsay.security.crypto import MASTER_KEY_VARIABLE, KeyProvider, LocalKeyProvider
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import SecretStr
from redis import Redis
from sqlalchemy import Engine

from dbsay_api.audit import audit_router
from dbsay_api.auth.dependencies import require_csrf_header
from dbsay_api.auth.github import HttpGitHub
from dbsay_api.auth.routes import auth_router, me_router
from dbsay_api.connections.routes import connections_router
from dbsay_api.conversations import conversations_router
from dbsay_api.dashboards.routes import dashboards_router
from dbsay_api.databases import DatabaseOpener, LocalOpener, RemoteOpener
from dbsay_api.demo import MemoryCachedLLM, demo_router
from dbsay_api.errors import install_error_handlers
from dbsay_api.feedback import feedback_router
from dbsay_api.health import (
    DatabaseReady,
    ModelReady,
    ReadinessCheck,
    RedisReady,
    health_router,
)
from dbsay_api.jobs import jobs_router
from dbsay_api.limits import MemoryBuckets, RedisBuckets, TokenBuckets
from dbsay_api.members import invites_router, members_router
from dbsay_api.middleware import BodyLimit, CatchUnexpected, RequestId, SecurityHeaders
from dbsay_api.platform_db import engine_for
from dbsay_api.replay import REPLAY_MODEL, ReplayLLMClient
from dbsay_api.services import Services
from dbsay_api.settings import ApiSettings
from dbsay_api.traces import traces_router
from dbsay_api.usage import usage_router
from dbsay_api.worker.celery_app import make_celery
from dbsay_api.worker.ingestion import INGEST, Ingestion
from dbsay_api.worker.jobs import CeleryJobs, JobRunners
from dbsay_api.writes import writes_router


def services_from(settings: ApiSettings) -> Services:
    """Build what the settings describe; anything not configured stays None."""
    github = None
    if settings.github_client_id and settings.github_client_secret:
        github = HttpGitHub(
            settings.github_client_id,
            settings.github_client_secret.get_secret_value(),
            settings.github_redirect_uri,
        )
    url = settings.database_url
    engine = engine_for(url.get_secret_value()) if url else None
    keys = LocalKeyProvider.from_environment() if os.environ.get(MASTER_KEY_VARIABLE) else None
    celery = _celery(settings)
    databases = _databases(settings, keys, celery)
    embedder = _embedder(settings) if engine is not None else None
    llm_config, llm = _model(settings)
    return Services(
        settings=settings,
        engine=engine,
        github=github,
        keys=keys,
        databases=databases,
        jobs=_jobs(engine, databases, celery, embedder, llm, llm_config),
        embedder=embedder,
        llm=llm,
        llm_config=llm_config,
        buckets=_buckets(settings),
    )


def _model(settings: ApiSettings) -> tuple[LLMConfig | None, LLMClient | None]:
    """The real model when one is configured; the replay file instead, outside production.
    In demo mode replies are cached, and ingestion gets this same client, so the sample's
    table descriptions come from the cache after the first visitor."""
    if settings.llm_replay_file:
        replay = LLMConfig(
            base_url="http://replay.invalid/v1", api_key=SecretStr("unused"), model=REPLAY_MODEL
        )
        return replay, ReplayLLMClient.from_file(settings.llm_replay_file)
    config = settings.llm()
    if config is None:
        return None, None
    client: LLMClient = OpenAICompatClient(config)
    if settings.demo:
        client = MemoryCachedLLM(client, settings.llm_cache_entries)
    return config, client


def _buckets(settings: ApiSettings) -> TokenBuckets:
    """Shared in Redis when there is one; wall-clock time, since every process must agree."""
    if settings.redis_url is None:
        return MemoryBuckets(time.monotonic)
    return RedisBuckets(Redis.from_url(settings.redis_url.get_secret_value()), time.time)


def _embedder(settings: ApiSettings) -> Embedder:
    from dbsay.embeddings.fastembed_impl import FastEmbedder  # imported only when needed

    return FastEmbedder(settings.embedding_model)  # loads the model on first use


def _celery(settings: ApiSettings) -> CeleryJobs | None:
    if settings.redis_url is None:
        return None
    url = settings.redis_url.get_secret_value()
    return CeleryJobs(make_celery(url), Redis.from_url(url))


def _databases(
    settings: ApiSettings, keys: KeyProvider | None, celery: CeleryJobs | None
) -> DatabaseOpener | None:
    """The executor when a queue is configured; otherwise this process, if it has the key."""
    if celery is not None:
        return RemoteOpener(celery.app, celery.redis)
    if keys is not None:
        return LocalOpener(keys, settings.egress())
    return None


def _jobs(
    engine: Engine | None,
    databases: DatabaseOpener | None,
    celery: CeleryJobs | None,
    embedder: Embedder | None,
    llm: LLMClient | None,
    llm_config: LLMConfig | None,
) -> JobRunners | None:
    """With Celery the handlers run on the pipeline worker; these run only in this process."""
    if engine is None or databases is None or embedder is None:
        return None
    model = llm_config.model if llm_config else None
    handlers = {INGEST: Ingestion(databases, engine, embedder, llm=llm, model=model)}
    return JobRunners(engine, handlers, celery)


def readiness_of(services: Services) -> list[ReadinessCheck]:
    """What `/readyz` checks: each part this process was set up with."""
    checks: list[ReadinessCheck] = []
    if services.engine is not None:
        checks.append(DatabaseReady(services.engine))
    if services.settings.redis_url is not None:
        url = services.settings.redis_url.get_secret_value()
        checks.append(RedisReady(Redis.from_url(url, socket_connect_timeout=2, socket_timeout=2)))
    if services.embedder is not None:
        checks.append(ModelReady(services.embedder))
    return checks


def create_app(
    settings: ApiSettings | None = None,
    readiness: Sequence[ReadinessCheck] | None = None,
    services: Services | None = None,
) -> FastAPI:
    """Build the API. Everything it depends on can be passed in, so tests build their own."""
    if services is None:
        services = services_from(settings or ApiSettings.from_environment())
    # The CSRF check is on the app, not on routers, so no route added later can miss it.
    # The schema stays public (the project is open source); the pages that try requests out
    # don't ship in production.
    interactive = services.settings.environment != "production"
    app = FastAPI(
        title="dbsay",
        version="0.1.0",
        openapi_url="/openapi.json",
        docs_url="/docs" if interactive else None,
        redoc_url="/redoc" if interactive else None,
        dependencies=[Depends(require_csrf_header)],
    )
    app.state.services = services
    install_error_handlers(app)
    app.include_router(health_router(readiness_of(services) if readiness is None else readiness))
    app.include_router(auth_router())
    app.include_router(me_router())
    app.include_router(connections_router())
    app.include_router(jobs_router())
    app.include_router(conversations_router())
    app.include_router(dashboards_router())
    app.include_router(writes_router())
    app.include_router(feedback_router())
    app.include_router(traces_router())
    app.include_router(usage_router())
    app.include_router(audit_router())
    app.include_router(members_router())
    app.include_router(invites_router())
    app.include_router(demo_router())
    # Added last runs first: the security headers go on every answer, even one a middleware
    # gives; the request id exists before any other middleware can fail; and CatchUnexpected
    # sits closest to the routes so its answer still gets the id and CORS.
    app.add_middleware(CatchUnexpected)
    app.add_middleware(BodyLimit, max_bytes=services.settings.max_body_bytes)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(services.settings.cors_origins),
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
        allow_headers=["authorization", "content-type", "idempotency-key", "x-request-id"],
        expose_headers=["x-request-id"],
    )
    app.add_middleware(RequestId)
    app.add_middleware(SecurityHeaders)
    return app
