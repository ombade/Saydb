"""What one question may spend (LLD 13.2)."""

import time
from collections.abc import Callable

from pydantic import BaseModel, ConfigDict

from proto.errors import BudgetExceeded


class BudgetConfig(BaseModel):
    """`question_deadline_s` is None for evals, where waiting for a rate limit is fine."""

    model_config = ConfigDict(frozen=True)

    max_llm_calls_per_question: int = 8
    max_tool_calls_per_question: int = 6
    max_tokens_per_question: int = 60_000
    question_deadline_s: float | None = 45


class QuestionBudget:
    """Counts calls, tokens and time for one question. Each check raises BudgetExceeded."""

    def __init__(
        self, config: BudgetConfig | None = None, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._config = config or BudgetConfig()
        self._clock = clock
        self._started = clock()
        self.llm_calls = 0
        self.tool_calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.latency_ms = 0.0

    def charge_llm_call(self) -> None:
        """Count a call before it is sent."""
        config = self._config
        remaining = self.remaining_s()
        if remaining is not None and remaining <= 0:
            raise BudgetExceeded(f"the question took longer than {config.question_deadline_s:g} s")
        if self.llm_calls >= config.max_llm_calls_per_question:
            raise BudgetExceeded(
                f"the question used all {config.max_llm_calls_per_question} model calls"
            )
        if self.input_tokens + self.output_tokens >= config.max_tokens_per_question:
            raise BudgetExceeded(f"the question used its {config.max_tokens_per_question:,} tokens")
        self.llm_calls += 1

    def charge_tool_call(self) -> None:
        if self.tool_calls >= self._config.max_tool_calls_per_question:
            raise BudgetExceeded(
                f"the question used all {self._config.max_tool_calls_per_question} tool calls"
            )
        self.tool_calls += 1

    def add_tokens(self, input_tokens: int, output_tokens: int, latency_ms: float = 0) -> None:
        """Record what a call used. Only known afterwards, so the next call is what gets refused.

        `latency_ms` is the model's own time, without waits for a rate limit.
        """
        self.latency_ms += latency_ms
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens

    @property
    def llm_calls_left(self) -> int:
        return max(0, self._config.max_llm_calls_per_question - self.llm_calls)

    @property
    def tool_calls_left(self) -> int:
        return max(0, self._config.max_tool_calls_per_question - self.tool_calls)

    def remaining_s(self) -> float | None:
        if self._config.question_deadline_s is None:
            return None
        return self._started + self._config.question_deadline_s - self._clock()
