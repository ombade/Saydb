"""Which provider and model to use (ADR 0001)."""

import os
from pathlib import Path

from dbsay.config import LLMConfig
from dbsay.errors import ConfigError
from dotenv import dotenv_values
from pydantic import SecretStr

from proto.config import REPO_ROOT

LLM_CACHE = REPO_ROOT / ".cache" / "llm"


def load_llm_config(env_file: Path = REPO_ROOT / ".env") -> LLMConfig:
    """Read the Groq key from the environment or .env. Raises ConfigError if there is none."""
    key = os.environ.get("GROQ_KEY") or dotenv_values(env_file).get("GROQ_KEY")
    if not key:
        raise ConfigError("GROQ_KEY is not set", hint="Create a key at Groq and put it in .env.")
    return LLMConfig(
        base_url="https://api.groq.com/openai/v1",
        api_key=SecretStr(key),
        model="openai/gpt-oss-120b",
        small_model="openai/gpt-oss-20b",
    )
