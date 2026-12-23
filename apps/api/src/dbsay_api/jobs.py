"""/v1/jobs: progress of background work, and cancelling it (LLD 15)."""

from typing import Annotated

from dbsay.errors import ConfigError, NotFound
from dbsay.jobs.base import JobRunner, JobStatus
from fastapi import APIRouter, Depends

from dbsay_api.auth.dependencies import CurrentPrincipal, Principal, require_role
from dbsay_api.connections.ingestion import JobOut
from dbsay_api.services import Services, services
from dbsay_api.worker.jobs import JobRunners

Found = Annotated[Services, Depends(services)]
Admin = Annotated[Principal, Depends(require_role("admin"))]


def jobs_of(found: Services) -> JobRunners:
    if found.jobs is None:
        raise ConfigError(
            "the API can't run background jobs",
            hint="Set DBSAY_API_DATABASE_URL and DBSAY_MASTER_KEY, and DBSAY_API_REDIS_URL"
            " to run them on workers.",
        )
    return found.jobs


def _status(jobs: JobRunner, job_id: str) -> JobStatus:
    try:
        return jobs.status(job_id)
    except KeyError:
        raise NotFound("that job doesn't exist in this workspace") from None


def jobs_router() -> APIRouter:
    router = APIRouter(prefix="/v1/jobs", tags=["jobs"])

    @router.get("/{job_id}")
    def show(job_id: str, principal: CurrentPrincipal, found: Found) -> JobOut:
        return JobOut.of(_status(jobs_of(found).for_tenant(principal.tenant_id), job_id))

    @router.post("/{job_id}/cancel")
    def cancel(job_id: str, principal: Admin, found: Found) -> JobOut:
        """Ask the job to stop. It stops between steps; what it finished is kept."""
        jobs = jobs_of(found).for_tenant(principal.tenant_id)
        job = _status(jobs, job_id)
        if job.active:
            jobs.cancel(job_id)
        return JobOut.of(_status(jobs, job_id))

    return router
