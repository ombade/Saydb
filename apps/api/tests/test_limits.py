"""The token bucket in memory, and the rate check built on it. No Redis, no database."""

import pytest
from dbsay_api.limits import MemoryBuckets, RateLimited, check_rate
from dbsay_api.settings import ApiSettings


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def test_a_full_bucket_lets_a_burst_through_then_one_per_interval():
    clock = Clock()
    buckets = MemoryBuckets(clock)

    burst = [buckets.take("user:a", 3, 0.5) for _ in range(3)]
    refused = buckets.take("user:a", 3, 0.5)
    clock.now += 2
    after_two_seconds = buckets.take("user:a", 3, 0.5)

    assert burst == [0, 0, 0]
    assert refused == pytest.approx(2.0)
    assert after_two_seconds == 0


def test_a_bucket_never_holds_more_than_its_capacity():
    clock = Clock()
    buckets = MemoryBuckets(clock)
    buckets.take("user:a", 2, 1)
    clock.now += 3_600

    assert [buckets.take("user:a", 2, 1) for _ in range(3)] == [0, 0, pytest.approx(1.0)]


def test_each_key_has_its_own_bucket():
    buckets = MemoryBuckets(Clock())
    buckets.take("user:a", 1, 1)

    assert buckets.take("user:b", 1, 1) == 0


def test_the_member_limit_says_when_to_come_back():
    settings = ApiSettings(questions_per_minute_user=2, questions_per_minute_address=100)
    buckets = MemoryBuckets(Clock())
    check_rate(buckets, settings, "u1", "10.0.0.1")
    check_rate(buckets, settings, "u1", "10.0.0.1")

    with pytest.raises(RateLimited) as raised:
        check_rate(buckets, settings, "u1", "10.0.0.1")

    assert raised.value.code == "rate_limited"
    assert raised.value.retry_after_s == 30
    assert "limit is 2" in raised.value.message


def test_many_members_from_one_address_meet_the_address_limit():
    settings = ApiSettings(questions_per_minute_user=100, questions_per_minute_address=2)
    buckets = MemoryBuckets(Clock())
    check_rate(buckets, settings, "u1", "10.0.0.1")
    check_rate(buckets, settings, "u2", "10.0.0.1")

    with pytest.raises(RateLimited):
        check_rate(buckets, settings, "u3", "10.0.0.1")
    check_rate(buckets, settings, "u3", "10.0.0.2")


def test_limits_must_be_positive():
    with pytest.raises(ValueError, match="greater than or equal to 1"):
        ApiSettings(daily_questions=0)
