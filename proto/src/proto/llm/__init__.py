"""Talking to a language model (LLD sections 6.2 and 13)."""

from dbsay.config import BudgetConfig, LLMConfig

from proto.llm.budget import QuestionBudget
from proto.llm.cache import CachedLLMClient
from proto.llm.config import load_llm_config
from proto.llm.fake import FakeLLMClient
from proto.llm.models import LLMClient, LLMResponse, Message, ToolCall, ToolSpec
from proto.llm.openai_compat import OpenAICompatClient
from proto.llm.prompts import Prompt, load_prompt

__all__ = [
    "BudgetConfig",
    "CachedLLMClient",
    "FakeLLMClient",
    "LLMClient",
    "LLMConfig",
    "LLMResponse",
    "Message",
    "OpenAICompatClient",
    "Prompt",
    "QuestionBudget",
    "ToolCall",
    "ToolSpec",
    "load_llm_config",
    "load_prompt",
]
