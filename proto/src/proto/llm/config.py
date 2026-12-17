"""Which provider and model to use (ADR 0001)."""

import os
from pathlib import Path

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, SecretStr

from proto.config import REPO_ROOT
from proto.errors import ConfigError


class LLMConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    base_url: str = "https://api.groq.com/openai/v1"
    api_key: SecretStr
    model: str = "openai/gpt-oss-120b"
    small_model: str = "openai/gpt-oss-20b"
    temperature: float = 0.0
    # Reasoning models spend part of this before they answer.
    max_output_tokens: int = 4_000
    request_timeout_s: float = 60
    max_retries: int = 4
    # A longer Retry-After means a daily limit. Waiting that long helps nobody.
    max_retry_wait_s: float = 90


def load_llm_config(env_file: Path = REPO_ROOT / ".env") -> LLMConfig:
    """Read the Groq key from the environment or .env. Raises ConfigError if there is none."""
    key = os.environ.get("GROQ_KEY") or dotenv_values(env_file).get("GROQ_KEY")
    if not key:
        raise ConfigError("GROQ_KEY is not set", hint="Create a key at Groq and put it in .env.")
    return LLMConfig(api_key=SecretStr(key))
