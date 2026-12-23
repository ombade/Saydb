"""/v1/usage: questions and tokens per day, and what is left of today's budget (LLD 13.2, 15)."""

from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import Connection, text

from dbsay_api.auth.dependencies import Principal, require_role, tenant_connection
from dbsay_api.limits import utc_day
from dbsay_api.services import Services, services


class DayUsage(BaseModel):
    day: date
    questions: int
    llm_calls: int
    tokens: int


class UsageOut(BaseModel):
    """`days` has one entry per day with any use, newest first; today is in `today` too."""

    today: DayUsage
    daily_questions: int
    daily_tokens: int
    questions_left: int
    tokens_left: int
    days: list[DayUsage]


def usage_router() -> APIRouter:
    router = APIRouter(prefix="/v1/usage", tags=["usage"])

    @router.get("")
    def show(
        principal: Annotated[Principal, Depends(require_role("admin"))],
        connection: Annotated[Connection, Depends(tenant_connection)],
        found: Annotated[Services, Depends(services)],
        days: Annotated[int, Query(ge=1, le=90)] = 30,
    ) -> UsageOut:
        today = utc_day(found.clock())
        history = daily_usage(connection, today - timedelta(days=days - 1))
        current = next(
            (day for day in history if day.day == today),
            DayUsage(day=today, questions=0, llm_calls=0, tokens=0),
        )
        settings = found.settings
        return UsageOut(
            today=current,
            daily_questions=settings.daily_questions,
            daily_tokens=settings.daily_tokens,
            questions_left=max(0, settings.daily_questions - current.questions),
            tokens_left=max(0, settings.daily_tokens - current.tokens),
            days=history,
        )

    return router


def daily_usage(connection: Connection, since: date) -> list[DayUsage]:
    rows = connection.execute(
        text(
            "select day, questions, llm_calls, tokens from usage_daily"
            " where day >= :since order by day desc"
        ),
        {"since": since},
    ).all()
    return [DayUsage.model_validate(row._asdict()) for row in rows]
