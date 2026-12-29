"""Rate limits, and the daily budget for questions (LLD 13.2, 15).

Two checks run before a question:

- a token bucket per member and one per client address (and in demo mode a daily one per
  address), in Redis when the API has one (so every
  API process shares it) and in memory otherwise. The capacity is the per-minute rate, so a
  burst of that many questions goes through and then one more each `60 / rate` seconds;
- the workspace's daily counters in `usage_daily`. A question is counted when it starts, in the
  same statement that checks the limit, so two at once can't both take the last one. Tokens and
  model calls are added from the trace when it finishes, so the question that crosses the token
  limit still completes and the next one is refused.

Typed SQL and the charts of dashboards have token buckets of their own and no daily budget,
since they make no model call.

The address is hashed before it becomes a Redis key. Behind a proxy, run uvicorn with
`--proxy-headers` and `--forwarded-allow-ips` so the address is the client's, not the proxy's.
"""

import hashlib
import math
import threading
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Protocol

from dbsay.errors import BudgetExceeded, DbSayError
from dbsay.observability.trace import Trace
from redis import Redis
from sqlalchemy import Engine, text

from dbsay_api.platform_db import tenant_transaction
from dbsay_api.settings import ApiSettings

# Refill, take one if there is one, and say how long until the next. Atomic in Redis.
TAKE = """
local capacity = tonumber(ARGV[1])
local rate = tonumber(ARGV[2])
local now = tonumber(ARGV[3])
local stored = redis.call('HMGET', KEYS[1], 'tokens', 'at')
local tokens = tonumber(stored[1]) or capacity
local at = tonumber(stored[2]) or now
tokens = math.min(capacity, tokens + math.max(0, now - at) * rate)
local wait = 0
if tokens >= 1 then tokens = tokens - 1 else wait = (1 - tokens) / rate end
redis.call('HSET', KEYS[1], 'tokens', tostring(tokens), 'at', tostring(now))
redis.call('EXPIRE', KEYS[1], math.ceil(capacity / rate) + 1)
return tostring(wait)
"""


class RateLimited(DbSayError):
    """Too many requests in a short time. `retry_after_s` says when the next one goes through."""

    code = "rate_limited"

    def __init__(self, message: str, retry_after_s: int) -> None:
        super().__init__(message, hint=f"Try again in {retry_after_s} s.")
        self.retry_after_s = retry_after_s


class TokenBuckets(Protocol):
    def take(self, key: str, capacity: int, per_second: float) -> float:
        """Take one token. Returns 0 if there was one, otherwise the seconds until there is."""
        ...


class MemoryBuckets:
    """For one API process: demo mode and tests."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def take(self, key: str, capacity: int, per_second: float) -> float:
        with self._lock:
            now = self._clock()
            tokens, at = self._buckets.get(key, (float(capacity), now))
            tokens = min(capacity, tokens + max(0.0, now - at) * per_second)
            wait = 0.0
            if tokens >= 1:
                tokens -= 1
            else:
                wait = (1 - tokens) / per_second
            self._buckets[key] = (tokens, now)
            return wait


class RedisBuckets:
    """Shared by every API process. The clock is passed in so tests can move it."""

    def __init__(self, redis: Redis, clock: Callable[[], float]) -> None:
        self._take = redis.register_script(TAKE)
        self._clock = clock

    def take(self, key: str, capacity: int, per_second: float) -> float:
        wait = self._take(keys=[f"dbsay:rate:{key}"], args=[capacity, per_second, self._clock()])
        return float(wait.decode() if isinstance(wait, bytes) else wait)


def check_rate(buckets: TokenBuckets, settings: ApiSettings, user_id: str, address: str) -> None:
    """Raises RateLimited when the member or the address asked too often in the last minute."""
    _check_minute(
        buckets,
        (f"user:{user_id}", settings.questions_per_minute_user),
        (f"address:{_hashed(address)}", settings.questions_per_minute_address),
        what="questions",
    )
    if settings.demo:
        check_daily_address(
            buckets, "questions", address, settings.demo_questions_per_day_address, "questions"
        )


def check_sql_rate(
    buckets: TokenBuckets, settings: ApiSettings, user_id: str, address: str
) -> None:
    """The same for typed SQL, in buckets of its own: running queries doesn't use up questions."""
    _check_minute(
        buckets,
        (f"sql-user:{user_id}", settings.sql_per_minute_user),
        (f"sql-address:{_hashed(address)}", settings.sql_per_minute_address),
        what="queries",
    )
    if settings.demo:
        check_daily_address(
            buckets, "sql", address, settings.demo_sql_per_day_address, "SQL queries"
        )


def check_chart_rate(
    buckets: TokenBuckets, settings: ApiSettings, user_id: str, address: str
) -> None:
    """The same for the charts of dashboards, which run several at a time."""
    _check_minute(
        buckets,
        (f"chart-user:{user_id}", settings.charts_per_minute_user),
        (f"chart-address:{_hashed(address)}", settings.charts_per_minute_address),
        what="charts",
    )
    if settings.demo:
        check_daily_address(
            buckets, "chart", address, settings.demo_charts_per_day_address, "charts"
        )


def _check_minute(buckets: TokenBuckets, *checks: tuple[str, int], what: str) -> None:
    for key, per_minute in checks:
        wait = buckets.take(key, per_minute, per_minute / 60)
        if wait > 0:
            raise RateLimited(
                f"too many {what} in a minute; the limit is {per_minute}",
                retry_after_s=max(1, math.ceil(wait)),
            )


def check_daily_address(
    buckets: TokenBuckets, kind: str, address: str, per_day: int, what: str
) -> None:
    """Raises RateLimited when `address` has used its `per_day` of `kind` in the last 24 hours.

    A bucket that refills over a day, rather than counters reset at midnight: a demo visitor
    can't double their share by asking just before and just after midnight.
    """
    wait = buckets.take(f"{kind}-day:{_hashed(address)}", per_day, per_day / 86_400)
    if wait > 0:
        raise RateLimited(
            f"this address has used its {per_day} {what} for the day",
            retry_after_s=max(1, math.ceil(wait)),
        )


def reserve_question(engine: Engine, tenant_id: str, settings: ApiSettings, today: date) -> None:
    """Count one question for today. Raises BudgetExceeded when the workspace has used its
    questions or tokens for the day."""
    with tenant_transaction(engine, tenant_id) as connection:
        counted = connection.execute(
            text(
                "insert into usage_daily (tenant_id, day, questions) values (:tenant, :day, 1)"
                " on conflict (tenant_id, day) do update set questions = usage_daily.questions + 1"
                " where usage_daily.questions < :questions and usage_daily.tokens < :tokens"
                " returning questions"
            ),
            {
                "tenant": tenant_id,
                "day": today,
                "questions": settings.daily_questions,
                "tokens": settings.daily_tokens,
            },
        ).scalar_one_or_none()
    if counted is None:
        raise BudgetExceeded(
            "this workspace has used its questions for today",
            hint="The budget resets at midnight UTC. An admin can see the numbers on /usage.",
        )


def record_usage(engine: Engine, tenant_id: str, trace: Trace, today: date) -> None:
    """Add a finished question's model calls and tokens to today's counters."""
    calls = sum(span.llm_calls for span in trace.spans)
    tokens = sum(span.input_tokens + span.output_tokens for span in trace.spans)
    with tenant_transaction(engine, tenant_id) as connection:
        connection.execute(
            text(
                "insert into usage_daily (tenant_id, day, llm_calls, tokens)"
                " values (:tenant, :day, :calls, :tokens)"
                " on conflict (tenant_id, day) do update set"
                " llm_calls = usage_daily.llm_calls + excluded.llm_calls,"
                " tokens = usage_daily.tokens + excluded.tokens"
            ),
            {"tenant": tenant_id, "day": today, "calls": calls, "tokens": tokens},
        )


def utc_day(moment: datetime) -> date:
    """The day the budget counts in: midnight to midnight UTC."""
    return moment.astimezone(UTC).date()


def _hashed(address: str) -> str:
    return hashlib.sha256(address.encode()).hexdigest()[:24]
