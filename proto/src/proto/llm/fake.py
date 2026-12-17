"""A client for tests that replays prepared replies."""

from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel

from proto.llm.budget import QuestionBudget
from proto.llm.models import LLMResponse, Message, ToolSpec, prompts_used


class FakeLLMClient:
    """Gives the replies in order and records the messages it got. An exception is raised.

    A reply to a call with a schema has to be JSON that fits. Running out of replies is an
    AssertionError, because then the code under test made a call the test didn't expect.
    """

    def __init__(self, replies: Iterable[str | LLMResponse | Exception]) -> None:
        self._replies = list(replies)
        self.requests: list[list[Message]] = []

    @property
    def identity(self) -> dict[str, Any]:
        return {"model": "fake"}

    def complete(
        self,
        messages: list[Message],
        *,
        budget: QuestionBudget,
        tools: list[ToolSpec] | None = None,
        response_schema: type[BaseModel] | None = None,
        model: str | None = None,
    ) -> LLMResponse:
        budget.charge_llm_call()
        self.requests.append(list(messages))
        if not self._replies:
            raise AssertionError(f"unexpected model call number {len(self.requests)}")
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, str):
            reply = LLMResponse(text=reply)
        budget.add_tokens(reply.input_tokens, reply.output_tokens)
        parsed = None
        if response_schema is not None and not reply.tool_calls:
            parsed = response_schema.model_validate_json(reply.text)
        return reply.model_copy(
            update={"parsed": parsed, "model": model or "fake", "prompts": prompts_used(messages)}
        )
