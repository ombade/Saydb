"""Demo mode without a database: settings, the public info, the reply cache and the limits per
address. The parts that need the platform database are in test_demo_api.py."""

import itertools

import pytest
from dbsay.errors import ConfigError, LLMUnavailable, PermissionDenied
from dbsay.llm import FakeLLMClient, Message
from dbsay.llm.budget import QuestionBudget
from dbsay_api.app import create_app, services_from
from dbsay_api.demo import MemoryCachedLLM, refuse_own_database
from dbsay_api.limits import MemoryBuckets, RateLimited, check_daily_address, check_rate
from dbsay_api.settings import ApiSettings
from fastapi.testclient import TestClient
from pydantic import BaseModel, SecretStr, ValidationError

SECRET = SecretStr("k" * 40)
SAMPLE = SecretStr("postgresql://dbsay_read:pw@sample.example:5432/pagila")


def demo(**changes: object) -> ApiSettings:
    return ApiSettings.model_validate(
        {"jwt_secret": SECRET, "mode": "demo", "sample_read_dsn": SAMPLE, **changes}
    )


def question(text: str) -> list[Message]:
    return [Message(role="user", content=text)]


class Count(BaseModel):
    films: int


# Settings


def test_demo_mode_needs_the_sample_database():
    with pytest.raises(ValidationError, match="sample_read_dsn"):
        ApiSettings(jwt_secret=SECRET, mode="demo")


def test_demo_mode_refuses_redis_because_it_runs_in_one_process():
    with pytest.raises(ValidationError, match="one process"):
        demo(redis_url=SecretStr("redis://localhost:6379/0"))


def test_demo_settings_come_from_the_environment():
    settings = ApiSettings.from_environment(
        {
            "DBSAY_API_MODE": "demo",
            "DBSAY_API_SAMPLE_READ_DSN": SAMPLE.get_secret_value(),
            "DBSAY_API_TRY_THESE": "How many films, by rating?; Which store has more staff?",
        }
    )

    assert settings.demo
    assert settings.try_these == ("How many films, by rating?", "Which store has more staff?")
    assert "pw" not in repr(settings)


def test_an_empty_variable_counts_as_unset():
    settings = ApiSettings.from_environment(
        {
            "DBSAY_API_MODE": "demo",
            "DBSAY_API_SAMPLE_READ_DSN": SAMPLE.get_secret_value(),
            "DBSAY_API_REDIS_URL": "",
            "DBSAY_API_TEST_LOGIN": "",
        }
    )

    assert settings.redis_url is None
    assert settings.test_login is False


def test_a_demo_setting_that_is_wrong_is_named_without_its_value():
    with pytest.raises(ConfigError) as caught:
        ApiSettings.from_environment({"DBSAY_API_MODE": "party"})

    assert "DBSAY_API_MODE" in str(caught.value)
    assert "party" not in str(caught.value)


# Public info


def test_info_says_full_mode_and_suggests_nothing_outside_the_demo():
    client = TestClient(create_app(ApiSettings(jwt_secret=SECRET)))

    response = client.get("/v1/info")

    assert response.status_code == 200
    assert response.json() == {
        "mode": "full",
        "connect_own_database": True,
        "sample_name": None,
        "try_these": [],
    }


def test_info_in_the_demo_gives_the_sample_and_the_questions_without_a_session():
    client = TestClient(create_app(demo()))

    body = client.get("/v1/info").json()

    assert body["mode"] == "demo"
    assert body["connect_own_database"] is False
    assert body["sample_name"] == "Pagila (sample)"
    assert body["try_these"][0] == "How many films are in each category?"
    assert "sample.example" not in str(body)


def test_info_says_own_databases_are_allowed_when_the_demo_allows_them():
    client = TestClient(create_app(demo(allow_byodb=True)))

    assert client.get("/v1/info").json()["connect_own_database"] is True


# Connecting another database


def test_the_demo_refuses_other_databases():
    with pytest.raises(PermissionDenied, match="only to its sample database"):
        refuse_own_database(demo())


@pytest.mark.parametrize(
    "settings", [ApiSettings(jwt_secret=SECRET), demo(allow_byodb=True)], ids=["full", "byodb"]
)
def test_other_databases_are_allowed_outside_the_demo_or_when_turned_on(settings: ApiSettings):
    refuse_own_database(settings)


# The reply cache


def test_the_same_prompt_twice_calls_the_model_once():
    model = FakeLLMClient(['{"films": 1000}'])
    cached = MemoryCachedLLM(model, entries=10)

    first = cached.complete(question("films?"), budget=QuestionBudget(), response_schema=Count)
    again = cached.complete(question("films?"), budget=QuestionBudget(), response_schema=Count)

    assert len(model.requests) == 1
    assert again.parsed == first.parsed == Count(films=1000)
    assert again.cached
    assert not first.cached
    assert (cached.hits, cached.misses) == (1, 1)


def test_a_cached_reply_still_counts_against_the_question_budget():
    cached = MemoryCachedLLM(FakeLLMClient(["1000"]), entries=10)
    cached.complete(question("films?"), budget=QuestionBudget())
    budget = QuestionBudget()

    cached.complete(question("films?"), budget=budget)

    assert budget.llm_calls == 1


def test_a_different_prompt_or_model_is_a_different_entry():
    model = FakeLLMClient(["1", "2", "3"])
    cached = MemoryCachedLLM(model, entries=10)

    cached.complete(question("films?"), budget=QuestionBudget())
    cached.complete(question("actors?"), budget=QuestionBudget())
    cached.complete(question("films?"), budget=QuestionBudget(), model="small")

    assert len(model.requests) == 3


def test_the_oldest_reply_goes_when_the_cache_is_full():
    model = FakeLLMClient(["1", "2", "3", "4"])
    cached = MemoryCachedLLM(model, entries=2)
    for text in ("films?", "actors?", "stores?"):
        cached.complete(question(text), budget=QuestionBudget())

    cached.complete(question("films?"), budget=QuestionBudget())

    assert len(model.requests) == 4


def test_a_used_reply_is_kept_over_an_older_unused_one():
    model = FakeLLMClient(["1", "2", "3"])
    cached = MemoryCachedLLM(model, entries=2)
    cached.complete(question("films?"), budget=QuestionBudget())
    cached.complete(question("actors?"), budget=QuestionBudget())
    cached.complete(question("films?"), budget=QuestionBudget())  # a hit: films is newest now

    cached.complete(question("stores?"), budget=QuestionBudget())  # pushes out actors
    cached.complete(question("films?"), budget=QuestionBudget())

    assert len(model.requests) == 3


def test_a_failed_call_is_not_kept():
    model = FakeLLMClient([LLMUnavailable("the model is down"), "1000"])
    cached = MemoryCachedLLM(model, entries=10)
    with pytest.raises(LLMUnavailable):
        cached.complete(question("films?"), budget=QuestionBudget())

    reply = cached.complete(question("films?"), budget=QuestionBudget())

    assert reply.text == "1000"
    assert len(model.requests) == 2


def test_the_demo_caches_the_real_model_and_full_mode_does_not():
    model = {
        "llm_base_url": "https://llm.example/v1",
        "llm_api_key": SecretStr("unused"),
        "llm_model": "m",
    }

    assert isinstance(services_from(demo(**model)).llm, MemoryCachedLLM)
    full = ApiSettings.model_validate({"jwt_secret": SECRET, **model})
    assert not isinstance(services_from(full).llm, MemoryCachedLLM)


# Limits per address


def ticking() -> MemoryBuckets:
    """A clock that moves one second a call: within a minute, far from a day."""
    seconds = itertools.count()
    return MemoryBuckets(lambda: float(next(seconds)))


def test_the_demo_limits_questions_per_address_per_day():
    settings = demo(questions_per_minute_address=1_000, demo_questions_per_day_address=3)
    buckets = ticking()
    for person in ("ana", "ben", "cy"):
        check_rate(buckets, settings, person, "203.0.113.9")

    with pytest.raises(RateLimited, match="its 3 questions for the day") as caught:
        check_rate(buckets, settings, "dee", "203.0.113.9")

    assert caught.value.retry_after_s > 60 * 60
    check_rate(buckets, settings, "dee", "198.51.100.4")  # another address still asks


def test_full_mode_has_no_daily_limit_per_address():
    settings = ApiSettings(
        jwt_secret=SECRET, questions_per_minute_address=1_000, demo_questions_per_day_address=3
    )
    buckets = ticking()

    for person in ("ana", "ben", "cy", "dee", "eve"):
        check_rate(buckets, settings, person, "203.0.113.9")


def test_each_kind_of_daily_limit_has_its_own_count():
    buckets = ticking()
    check_daily_address(buckets, "sample", "203.0.113.9", 1, "sample reads")

    check_daily_address(buckets, "questions", "203.0.113.9", 1, "questions")
    with pytest.raises(RateLimited, match="its 1 sample reads"):
        check_daily_address(buckets, "sample", "203.0.113.9", 1, "sample reads")
