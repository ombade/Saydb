"""Messages, tools and replies."""

from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, SerializeAsAny

from dbsay.llm.budget import QuestionBudget


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ToolSpec(Frozen):
    """A tool the model may call. `parameters` is a JSON schema."""

    name: str
    description: str
    parameters: dict[str, Any]


class ToolCall(Frozen):
    """`arguments` is the model's own text. It should be JSON, but nothing guarantees that."""

    id: str
    name: str
    arguments: str


class Message(Frozen):
    """`prompt` names the prompt file behind the text, like `baseline.v1`. It isn't sent."""

    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None  # on a tool message: the call it answers
    prompt: str | None = None


class LLMResponse(Frozen):
    """Tokens and latency add up both calls if the first reply didn't match the schema.

    `latency_ms` leaves out the waiting between retries. A cached reply keeps the original numbers.
    """

    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    parsed: SerializeAsAny[BaseModel] | None = None
    model: str = ""
    prompts: tuple[str, ...] = ()
    llm_calls: int = 1
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float = 0
    cached: bool = False


class LLMClient(Protocol):
    @property
    def identity(self) -> dict[str, Any]:
        """Everything in the client's setup that can change a reply, for the cache key."""
        ...

    def complete(
        self,
        messages: list[Message],
        *,
        budget: QuestionBudget,
        tools: list[ToolSpec] | None = None,
        response_schema: type[BaseModel] | None = None,
        model: str | None = None,
    ) -> LLMResponse:
        """Send the messages and return the reply.

        With `response_schema` the reply is JSON, checked and put in `parsed`. Raises
        BudgetExceeded before sending, LLMUnavailable, ConfigError for a refused key, and
        GenerationFailed if the reply doesn't match the schema twice in a row.
        """
        ...


def prompts_used(messages: list[Message]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(message.prompt for message in messages if message.prompt))
