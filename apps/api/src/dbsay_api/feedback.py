"""/v1/feedback: the asker says whether an answer was right (LLD 15)."""

from typing import Annotated

from fastapi import APIRouter, Depends

from dbsay_api.auth.dependencies import CurrentPrincipal, engine_of
from dbsay_api.connections.knowledge import FeedbackIn, FeedbackOut, give_feedback
from dbsay_api.services import Services, services


def feedback_router() -> APIRouter:
    router = APIRouter(prefix="/v1/feedback", tags=["feedback"])

    @router.post("")
    def give(
        given: FeedbackIn,
        principal: CurrentPrincipal,
        found: Annotated[Services, Depends(services)],
    ) -> FeedbackOut:
        """Only on the caller's own answers. Giving it again replaces it."""
        return give_feedback(engine_of(found), principal, given)

    return router
