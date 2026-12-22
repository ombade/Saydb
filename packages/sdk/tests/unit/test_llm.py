"""The model client against a scripted HTTP transport. Nothing here touches the network."""

import json
from pathlib import Path
from typing import Any

import httpx2
import pytest
from dbsay.config import BudgetConfig, LLMConfig
from dbsay.errors import BudgetExceeded, ConfigError, GenerationFailed, LLMUnavailable
from dbsay.evals.local import load_llm_config
from dbsay.llm import (
    CachedLLMClient,
    FakeLLMClient,
    LLMResponse,
    Message,
    OpenAICompatClient,
    QuestionBudget,
    ToolCall,
    ToolSpec,
)
from dbsay.prompts import load_prompt
from openai import DefaultHttpxClient
from pydantic import BaseModel, SecretStr

pytestmark = pytest.mark.unit

KEY = "gsk_made_up_key"
ASK = [Message(role="user", content="How many films are there?", prompt="baseline.v1")]
LOOKUP = ToolSpec(name="lookup_table", description="Columns of a table.", parameters={})


class Verdict(BaseModel):
    complete: bool


def reply(text: str | None = "select 1", **message: Any) -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "id": "1",
            "object": "chat.completion",
            "created": 0,
            "model": "m",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": text, **message},
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        },
    )


def failure(status: int, code: str = "", **headers: str) -> httpx2.Response:
    body = {"error": {"message": f"key {KEY} and the prompt", "code": code}}
    return httpx2.Response(status, json=body, headers=headers)


class Provider:
    """Answers requests with the scripted responses, in order."""

    def __init__(self, *responses: httpx2.Response | Exception) -> None:
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []
        self.waits: list[float] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(json.loads(request.content))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    def client(self, **config: Any) -> OpenAICompatClient:
        return OpenAICompatClient(
            LLMConfig(
                base_url="https://llm.example/v1", model="m", api_key=SecretStr(KEY), **config
            ),
            http_client=DefaultHttpxClient(transport=httpx2.MockTransport(self)),
            sleep=self.waits.append,
        )


def patient() -> QuestionBudget:
    return QuestionBudget(BudgetConfig(question_deadline_s=None))


def test_plain_reply():
    budget = patient()
    response = Provider(reply()).client().complete(ASK, budget=budget)
    assert (response.text, response.input_tokens, response.output_tokens) == ("select 1", 10, 5)
    assert response.prompts == ("baseline.v1",)
    assert (budget.llm_calls, budget.input_tokens, budget.output_tokens) == (1, 10, 5)


def test_rate_limit_waits_as_long_as_the_provider_says():
    provider = Provider(failure(429, **{"retry-after": "7"}), reply())
    budget = patient()
    assert provider.client().complete(ASK, budget=budget).text == "select 1"
    assert provider.waits == [7.0]
    assert budget.llm_calls == 1


def test_outages_back_off():
    provider = Provider(failure(503), httpx2.ConnectError("refused"), failure(500), reply())
    provider.client().complete(ASK, budget=patient())
    assert len(provider.waits) == 3
    assert all(wait <= limit for wait, limit in zip(provider.waits, (1, 2, 4), strict=True))


def test_gives_up_after_the_last_retry():
    provider = Provider(*[failure(429)] * 3)
    with pytest.raises(LLMUnavailable, match="rate limit"):
        provider.client(max_retries=2).complete(ASK, budget=patient())
    assert len(provider.requests) == 3


def test_does_not_wait_for_a_daily_limit():
    provider = Provider(failure(429, **{"retry-after": "5000"}))
    with pytest.raises(LLMUnavailable) as caught:
        provider.client().complete(ASK, budget=patient())
    assert caught.value.hint == "Try again in 5000 s."
    assert provider.waits == []


def test_does_not_retry_a_request_that_can_never_pass():
    # Groq's answer when one request is over the limit for a whole minute.
    body = {"error": {"message": "Request too large for model `m`", "code": "rate_limit_exceeded"}}
    provider = Provider(httpx2.Response(429, json=body))
    with pytest.raises(LLMUnavailable, match="larger than"):
        provider.client().complete(ASK, budget=patient())
    assert provider.waits == []


def test_does_not_wait_past_the_deadline():
    provider = Provider(failure(429, **{"retry-after": "30"}))
    budget = QuestionBudget(BudgetConfig(question_deadline_s=20), clock=lambda: 0.0)
    with pytest.raises(LLMUnavailable):
        provider.client().complete(ASK, budget=budget)
    assert provider.waits == []


@pytest.mark.parametrize(
    ("status", "error"), [(401, ConfigError), (400, LLMUnavailable), (413, LLMUnavailable)]
)
def test_other_refusals_are_not_retried_and_hide_the_message(status: int, error: type[Exception]):
    provider = Provider(failure(status))
    with pytest.raises(error) as caught:
        provider.client().complete(ASK, budget=patient())
    assert len(provider.requests) == 1
    assert KEY not in str(caught.value)
    assert caught.value.__context__ is None


def test_json_reply_is_parsed():
    provider = Provider(reply('{"complete": true}'))
    response = provider.client().complete(ASK, budget=patient(), response_schema=Verdict)
    assert response.parsed == Verdict(complete=True)
    assert provider.requests[0]["response_format"] == {"type": "json_object"}
    assert '"complete"' in provider.requests[0]["messages"][-1]["content"]


@pytest.mark.parametrize(
    "bad", [reply('{"complete": "maybe"}'), failure(400, "json_validate_failed")]
)
def test_invalid_json_is_asked_for_again_once(bad: httpx2.Response):
    provider = Provider(bad, reply('{"complete": false}'))
    budget = patient()
    response = provider.client().complete(ASK, budget=budget, response_schema=Verdict)
    assert response.parsed == Verdict(complete=False)
    assert response.llm_calls == budget.llm_calls == 2
    assert response.input_tokens == budget.input_tokens
    assert "Try again" in provider.requests[1]["messages"][-1]["content"]


def test_invalid_json_twice_is_an_error():
    provider = Provider(reply("no"), reply("still no"))
    with pytest.raises(GenerationFailed):
        provider.client().complete(ASK, budget=patient(), response_schema=Verdict)


def test_tool_calls_go_both_ways():
    call = {"id": "c1", "type": "function", "function": {"name": "lookup_table", "arguments": "{}"}}
    provider = Provider(reply(None, tool_calls=[call]), reply())
    client = provider.client()
    first = client.complete(ASK, budget=patient(), tools=[LOOKUP])
    assert first.tool_calls == (ToolCall(id="c1", name="lookup_table", arguments="{}"),)
    assert provider.requests[0]["tools"][0]["function"]["name"] == "lookup_table"
    conversation = [
        *ASK,
        Message(role="assistant", content="", tool_calls=first.tool_calls),
        Message(role="tool", content="film_id", tool_call_id="c1"),
    ]
    client.complete(conversation, budget=patient())
    assert provider.requests[1]["messages"][1]["tool_calls"] == [call]
    assert provider.requests[1]["messages"][2]["tool_call_id"] == "c1"


def test_budget_stops_the_call_before_it_is_sent():
    provider = Provider(reply())
    client = provider.client()
    budget = QuestionBudget(BudgetConfig(max_llm_calls_per_question=1))
    client.complete(ASK, budget=budget)
    with pytest.raises(BudgetExceeded, match="all 1 model calls"):
        client.complete(ASK, budget=budget)
    assert len(provider.requests) == 1


def test_budget_limits():
    now = 0.0
    budget = QuestionBudget(
        BudgetConfig(max_tokens_per_question=100, max_tool_calls_per_question=1), lambda: now
    )
    budget.charge_tool_call()
    with pytest.raises(BudgetExceeded, match="tool calls"):
        budget.charge_tool_call()
    budget.add_tokens(90, 10)
    with pytest.raises(BudgetExceeded, match="100 tokens"):
        budget.charge_llm_call()
    now = 45.0
    with pytest.raises(BudgetExceeded, match="longer than 45 s"):
        budget.charge_llm_call()


def test_second_identical_call_comes_from_the_cache(tmp_path: Path):
    provider = Provider(reply('{"complete": true}'))
    CachedLLMClient(provider.client(), tmp_path).complete(
        ASK, budget=patient(), response_schema=Verdict
    )
    again = CachedLLMClient(provider.client(), tmp_path)
    budget = patient()
    response = again.complete(ASK, budget=budget, response_schema=Verdict)
    assert (again.hits, again.misses, len(provider.requests)) == (1, 0, 1)
    assert response.cached
    assert response.parsed == Verdict(complete=True)
    assert (budget.llm_calls, budget.input_tokens) == (1, 10)


def test_anything_that_can_change_the_reply_misses_the_cache(tmp_path: Path):
    def ask(fake: FakeLLMClient | OpenAICompatClient, **options: Any) -> int:
        client = CachedLLMClient(fake, tmp_path)
        client.complete(options.pop("messages", ASK), budget=patient(), **options)
        return client.misses

    assert ask(FakeLLMClient(["{}"])) == 1
    renamed = [ASK[0].model_copy(update={"prompt": "baseline.v2"})]
    assert ask(FakeLLMClient([]), messages=renamed) == 0  # same text, so the same reply
    assert ask(FakeLLMClient(["a"]), messages=[Message(role="user", content="Other")]) == 1
    assert ask(FakeLLMClient(["a"]), tools=[LOOKUP]) == 1
    assert ask(FakeLLMClient(["a"]), model="small") == 1
    assert ask(FakeLLMClient(['{"complete": true}']), response_schema=Verdict) == 1
    assert ask(Provider(reply()).client()) == 1
    assert ask(Provider(reply()).client(temperature=0.5)) == 1


def test_failures_are_not_cached(tmp_path: Path):
    fake = FakeLLMClient([LLMUnavailable("down"), "select 1"])
    client = CachedLLMClient(fake, tmp_path)
    with pytest.raises(LLMUnavailable):
        client.complete(ASK, budget=patient())
    assert client.complete(ASK, budget=patient()).text == "select 1"


def test_fake_replays_and_then_complains():
    fake = FakeLLMClient([LLMResponse(text="one", input_tokens=3)])
    budget = patient()
    assert fake.complete(ASK, budget=budget).text == "one"
    assert budget.input_tokens == 3
    with pytest.raises(AssertionError, match="unexpected model call number 2"):
        fake.complete(ASK, budget=budget)
    assert fake.requests == [ASK, ASK]


def test_key_is_required_and_stays_hidden(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("GROQ_KEY", raising=False)
    env = tmp_path / "env"
    env.write_text("")
    with pytest.raises(ConfigError, match="GROQ_KEY is not set"):
        load_llm_config(env)
    env.write_text(f"GROQ_KEY={KEY}\n")
    config = load_llm_config(env)
    assert config.api_key.get_secret_value() == KEY
    assert KEY not in repr(config)
    assert KEY not in config.model_dump_json()


PROMPT = '+++\nname = "greet"\nversion = 2\ninputs = ["name"]\n+++\nHello {{ name }} & co.\n'


def test_prompt_is_loaded_and_rendered(tmp_path: Path):
    (tmp_path / "greet.v2.md").write_text(PROMPT)
    prompt = load_prompt("greet", 2, tmp_path)
    message = prompt.message("user", name="<b>")
    assert (message.content, message.prompt) == ("Hello <b> & co.", "greet.v2")
    with pytest.raises(ValueError, match="needs"):
        prompt.render()
    with pytest.raises(ValueError, match="needs"):
        prompt.render(name="a", extra="b")


def test_prompt_file_has_to_match_its_name(tmp_path: Path):
    (tmp_path / "greet.v3.md").write_text(PROMPT)
    with pytest.raises(ValueError, match=r"says it is greet\.v2"):
        load_prompt("greet", 3, tmp_path)
    (tmp_path / "greet.v4.md").write_text("Hello")
    with pytest.raises(ValueError, match="doesn't start with"):
        load_prompt("greet", 4, tmp_path)
