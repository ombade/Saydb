"""The app factory."""

from collections.abc import Sequence

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from dbsay_api.errors import install_error_handlers
from dbsay_api.health import ReadinessCheck, health_router
from dbsay_api.middleware import BodyLimit, CatchUnexpected, RequestId
from dbsay_api.settings import ApiSettings


def create_app(
    settings: ApiSettings | None = None, readiness: Sequence[ReadinessCheck] = ()
) -> FastAPI:
    """Build the API. Everything it depends on is passed in, so tests build their own."""
    settings = settings or ApiSettings.from_environment()
    app = FastAPI(title="dbsay", version="0.1.0", openapi_url="/openapi.json")
    install_error_handlers(app)
    app.include_router(health_router(readiness))
    # Added last runs first: the request id exists before any other middleware can fail, and
    # CatchUnexpected sits closest to the routes so its answer still gets the id and CORS.
    app.add_middleware(CatchUnexpected)
    app.add_middleware(BodyLimit, max_bytes=settings.max_body_bytes)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
        allow_headers=["authorization", "content-type", "idempotency-key", "x-request-id"],
        expose_headers=["x-request-id"],
    )
    app.add_middleware(RequestId)
    return app
