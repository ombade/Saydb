"""Liveness and readiness (LLD 15)."""

from collections.abc import Sequence
from typing import Protocol

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from dbsay_api.errors import error_body


class ReadinessCheck(Protocol):
    """One thing the API needs before it takes traffic: the platform database, Redis, the model."""

    name: str

    def ready(self) -> bool:
        """True when usable. Must return within a second or two and never raise."""
        ...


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
