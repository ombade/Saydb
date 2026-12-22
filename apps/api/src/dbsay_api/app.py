"""The app factory."""

import os
from collections.abc import Sequence

from dbsay.security.crypto import MASTER_KEY_VARIABLE, KeyProvider, LocalKeyProvider
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis import Redis

from dbsay_api.auth.dependencies import require_csrf_header
from dbsay_api.auth.github import HttpGitHub
from dbsay_api.auth.routes import auth_router, me_router
from dbsay_api.connections.routes import connections_router
from dbsay_api.databases import DatabaseOpener, LocalOpener, RemoteOpener
from dbsay_api.errors import install_error_handlers
from dbsay_api.health import ReadinessCheck, health_router
from dbsay_api.middleware import BodyLimit, CatchUnexpected, RequestId
from dbsay_api.platform_db import engine_for
from dbsay_api.services import Services
from dbsay_api.settings import ApiSettings
from dbsay_api.worker.celery_app import make_celery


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
    keys = LocalKeyProvider.from_environment() if os.environ.get(MASTER_KEY_VARIABLE) else None
    return Services(
        settings=settings,
        engine=engine_for(url.get_secret_value()) if url else None,
        github=github,
        keys=keys,
        databases=_databases(settings, keys),
    )


def _databases(settings: ApiSettings, keys: KeyProvider | None) -> DatabaseOpener | None:
    """The executor when a queue is configured; otherwise this process, if it has the key."""
    if settings.redis_url is not None:
        url = settings.redis_url.get_secret_value()
        return RemoteOpener(make_celery(url), Redis.from_url(url))
    if keys is not None:
        return LocalOpener(keys, settings.egress())
    return None


def create_app(
    settings: ApiSettings | None = None,
    readiness: Sequence[ReadinessCheck] = (),
    services: Services | None = None,
) -> FastAPI:
    """Build the API. Everything it depends on can be passed in, so tests build their own."""
    if services is None:
        services = services_from(settings or ApiSettings.from_environment())
    # The CSRF check is on the app, not on routers, so no route added later can miss it.
    app = FastAPI(
        title="dbsay",
        version="0.1.0",
        openapi_url="/openapi.json",
        dependencies=[Depends(require_csrf_header)],
    )
    app.state.services = services
    install_error_handlers(app)
    app.include_router(health_router(readiness))
    app.include_router(auth_router())
    app.include_router(me_router())
    app.include_router(connections_router())
    # Added last runs first: the request id exists before any other middleware can fail, and
    # CatchUnexpected sits closest to the routes so its answer still gets the id and CORS.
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
    return app
