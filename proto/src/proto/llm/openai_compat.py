"""Client for any provider that speaks the OpenAI chat API."""

import json
import logging
import random
import time
from collections.abc import Callable
from typing import Any

from openai import (
    APIConnectionError,
    APIStatusError,
    BadRequestError,
    DefaultHttpxClient,
    InternalServerError,
    OpenAI,
    OpenAIError,
    RateLimitError,
)
from openai.types.chat import ChatCompletion
from pydantic import BaseModel, ValidationError
from tenacity import RetryCallState, Retrying, retry_if_exception, stop_after_attempt

from proto.errors import ConfigError, DbSayError, GenerationFailed, LLMUnavailable
from proto.llm.budget import QuestionBudget
from proto.llm.config import LLMConfig
from proto.llm.models import LLMResponse, Message, ToolCall, ToolSpec, prompts_used

logger = logging.getLogger(__name__)

RETRYABLE = (RateLimitError, APIConnectionError, InternalServerError)
FIRST_WAIT_S = 1.0
# Groq checks JSON and tool calls itself and answers 400 when the model got them wrong.
MODEL_MISTAKES = {"json_validate_failed", "tool_use_failed"}
SCHEMA_INSTRUCTION = "Reply with one JSON object and nothing else. It has to match this JSON schema"


class _InvalidReply(Exception):
    def __init__(self, reply: LLMResponse, problem: str) -> None:
        super().__init__(problem)
        self.reply = reply
        self.problem = problem


class OpenAICompatClient:
    """Retries rate limits and outages, and asks once more when JSON doesn't match its schema."""

    def __init__(
        self,
        config: LLMConfig,
        *,
        http_client: DefaultHttpxClient | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._config = config
        self._sleep = sleep
        self._openai = OpenAI(
            api_key=config.api_key.get_secret_value(),
            base_url=config.base_url,
            timeout=config.request_timeout_s,
            max_retries=0,  # its own retries know nothing about the question's deadline
            http_client=http_client,
        )

    @property
    def identity(self) -> dict[str, Any]:
        config = self._config
        return {
            "base_url": config.base_url,
            "model": config.model,
            "temperature": config.temperature,
            "max_output_tokens": config.max_output_tokens,
        }

    def complete(
        self,
        messages: list[Message],
        *,
        budget: QuestionBudget,
        tools: list[ToolSpec] | None = None,
        response_schema: type[BaseModel] | None = None,
        model: str | None = None,
    ) -> LLMResponse:
        request = self._request(messages, tools, response_schema, model or self._config.model)
        prompts = prompts_used(messages)
        try:
            return self._ask(request, budget, response_schema, prompts)
        except _InvalidReply as invalid:
            first = invalid
        logger.info("model reply was invalid, asking again", extra={"model": request["model"]})
        request["messages"] += [
            {"role": "assistant", "content": first.reply.text or "(an invalid reply)"},
            {"role": "user", "content": f"That reply was invalid: {first.problem}\nTry again."},
        ]
        try:
            second = self._ask(request, budget, response_schema, prompts)
        except _InvalidReply:
            second = None
        if second is None:
            raise GenerationFailed("the model gave an invalid reply twice in a row")
        return second.model_copy(
            update={
                "llm_calls": 2,
                "input_tokens": first.reply.input_tokens + second.input_tokens,
                "output_tokens": first.reply.output_tokens + second.output_tokens,
                "latency_ms": first.reply.latency_ms + second.latency_ms,
            }
        )

    def _request(
        self,
        messages: list[Message],
        tools: list[ToolSpec] | None,
        response_schema: type[BaseModel] | None,
        model: str,
    ) -> dict[str, Any]:
        request: dict[str, Any] = {
            "model": model,
            "messages": [_wire_message(message) for message in messages],
            "temperature": self._config.temperature,
            "max_tokens": self._config.max_output_tokens,
        }
        if tools:
            request["tools"] = [{"type": "function", "function": t.model_dump()} for t in tools]
        if response_schema is not None:
            # Not every provider can enforce a schema, so it goes into the text as well.
            schema = json.dumps(response_schema.model_json_schema())
            request["messages"].append(
                {"role": "system", "content": f"{SCHEMA_INSTRUCTION}:\n{schema}"}
            )
            request["response_format"] = {"type": "json_object"}
        return request

    def _ask(
        self,
        request: dict[str, Any],
        budget: QuestionBudget,
        response_schema: type[BaseModel] | None,
        prompts: tuple[str, ...],
    ) -> LLMResponse:
        budget.charge_llm_call()
        completion, latency_ms = self._send(request, budget)
        usage = completion.usage
        message = completion.choices[0].message if completion.choices else None
        response = LLMResponse(
            text=(message.content if message else None) or "",
            tool_calls=tuple(
                ToolCall(id=call.id, name=call.function.name, arguments=call.function.arguments)
                for call in (message.tool_calls if message else None) or ()
                if call.type == "function"
            ),
            model=request["model"],
            prompts=prompts,
            input_tokens=usage.prompt_tokens if usage else 0,
            output_tokens=usage.completion_tokens if usage else 0,
            latency_ms=latency_ms,
        )
        budget.add_tokens(response.input_tokens, response.output_tokens, latency_ms)
        if response_schema is None or response.tool_calls:
            return response
        try:
            parsed = response_schema.model_validate_json(response.text)
        except ValidationError as error:
            raise _InvalidReply(response, str(error)) from None
        return response.model_copy(update={"parsed": parsed})

    def _send(
        self, request: dict[str, Any], budget: QuestionBudget
    ) -> tuple[ChatCompletion, float]:
        """Send one request, with retries. Returns the reply and how long the last attempt took."""
        retrying = Retrying(
            retry=retry_if_exception(lambda error: self._can_wait(error, budget)),
            stop=stop_after_attempt(self._config.max_retries + 1),
            wait=_wait_s,
            sleep=self._sleep,
            reraise=True,
        )
        failure: DbSayError
        try:
            return retrying(self._send_once, request)
        except BadRequestError as error:
            if error.code in MODEL_MISTAKES:
                raise _InvalidReply(
                    LLMResponse(), "it was not valid JSON for the request"
                ) from None
            failure = _translate(error)
        except OpenAIError as error:
            failure = _translate(error)
        # Outside the except block, so the original error isn't attached: a provider's message can
        # quote part of the key or the prompt.
        raise failure

    def _send_once(self, request: dict[str, Any]) -> tuple[ChatCompletion, float]:
        started = time.monotonic()
        completion: ChatCompletion = self._openai.chat.completions.create(**request)
        return completion, (time.monotonic() - started) * 1000

    def _can_wait(self, error: BaseException, budget: QuestionBudget) -> bool:
        if not isinstance(error, RETRYABLE) or _too_large(error):
            return False
        remaining = budget.remaining_s()
        limit = self._config.max_retry_wait_s
        if remaining is not None:
            limit = min(limit, remaining)
        return (_retry_after_s(error) or FIRST_WAIT_S) <= limit


def _wire_message(message: Message) -> dict[str, Any]:
    wire: dict[str, Any] = {"role": message.role, "content": message.content}
    if message.tool_calls:
        wire["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.arguments},
            }
            for call in message.tool_calls
        ]
    if message.tool_call_id is not None:
        wire["tool_call_id"] = message.tool_call_id
    return wire


def _wait_s(state: RetryCallState) -> float:
    """What the provider asks for, or a random time up to 1, 2, 4... seconds."""
    error = state.outcome.exception() if state.outcome else None
    asked = _retry_after_s(error)
    if asked is not None:
        return asked
    ceiling: float = FIRST_WAIT_S * 2 ** (state.attempt_number - 1)
    return random.uniform(0, ceiling)  # noqa: S311 - spreads load, isn't a secret


def _retry_after_s(error: BaseException | None) -> float | None:
    if not isinstance(error, APIStatusError):
        return None
    try:
        return max(0.0, float(error.response.headers["retry-after"]))
    except (KeyError, ValueError):  # missing, or a date, which these providers don't send
        return None


def _too_large(error: BaseException) -> bool:
    """Whether one request is over the provider's limit, so that waiting can't help.

    Groq answers 429, not 413, when the request alone is over a per-minute limit.
    """
    if not isinstance(error, APIStatusError):
        return False
    return error.status_code == 413 or (
        error.status_code == 429 and "request too large" in error.message.lower()
    )


def _translate(error: OpenAIError) -> DbSayError:
    if _too_large(error):
        return LLMUnavailable(
            "the request is larger than the provider's limit for one request",
            hint="Send less at a time, lower max_output_tokens, or use another model.",
        )
    if isinstance(error, RateLimitError):
        seconds = _retry_after_s(error)
        when = f"in {seconds:.0f} s" if seconds is not None else "later"
        return LLMUnavailable("the model's rate limit is used up", hint=f"Try again {when}.")
    if isinstance(error, APIConnectionError):
        return LLMUnavailable("the model provider can't be reached", hint="Try again later.")
    if isinstance(error, APIStatusError):
        if error.status_code in {401, 403}:
            return ConfigError("the model provider refused the API key", hint="Check GROQ_KEY.")
        code = f", {error.code}" if error.code else ""
        return LLMUnavailable(f"the model provider answered {error.status_code}{code}")
    return LLMUnavailable(f"the model call failed ({type(error).__name__})")
