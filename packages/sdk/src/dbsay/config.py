"""All settings (LLD 5)."""

import json
import os
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from dbsay.errors import ConfigError

PREFIX = "DBSAY_"
SEPARATOR = "__"
DEFAULT_FILE = Path("dbsay.toml")


class Section(BaseModel):
    """A misspelled setting is an error. Otherwise it would be ignored, and nobody would notice."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class LLMConfig(Section):
    provider: Literal["openai_compat"] = "openai_compat"
    base_url: str
    api_key: SecretStr
    model: str
    small_model: str | None = None  # for the rewrite and the completeness check
    temperature: float = 0.0
    # Reasoning models spend part of this before they answer.
    max_output_tokens: int = 4_000
    request_timeout_s: float = 60
    max_retries: int = 4
    # A longer Retry-After means a daily limit. Waiting that long helps nobody.
    max_retry_wait_s: float = 90


class BudgetConfig(Section):
    """`question_deadline_s` is None for evals, where waiting for a rate limit is fine."""

    max_llm_calls_per_question: int = 8
    max_tool_calls_per_question: int = 6
    max_generation_attempts: int = 3
    max_tokens_per_question: int = 60_000
    question_deadline_s: float | None = 45


class ExecutionConfig(Section):
    statement_timeout_ms: int = 15_000
    row_cap: int = 1_000
    preview_rows: int = 50
    write_lock_timeout_ms: int = 3_000
    approval_ttl_s: int = 600


class IngestionConfig(Section):
    describe_tables: bool = True
    describe_batch_tables: int = 20
    sample_distinct_values: bool = True
    max_distinct_values: int = 25
    distinct_sample_rows: int = 10_000
    include_schemas: tuple[str, ...] | None = None
    exclude_schemas: tuple[str, ...] = (
        "pg_catalog",
        "information_schema",
        "mysql",
        "sys",
        "performance_schema",
    )
    wide_table_columns: int = 40
    concurrency: int = 4


class RetrievalConfig(Section):
    top_k_tables: int = 10
    candidates_per_method: int = 30
    rrf_k: int = 60
    exact_boost: float = 0.05
    # How much of its score a table passes to the tables it has a key to or from, and how many
    # times. "customers in Japan" finds customer and country; address and city are in between.
    link_spread: float = 1.0
    link_steps: int = 3
    # The best hits of the search itself always stay. Without this, a table that matches perfectly
    # but has no keys loses to weak matches that have many.
    keep_best: int = 3
    max_bridge_tables: int = 5
    hub_penalty: float = 0.5
    methods: tuple[Literal["vector", "keyword"], ...] = ("vector", "keyword")
    # Tables past this many tokens of schema are named, not described; the model can look them up.
    max_context_tokens: int = 8_000


class EgressConfig(Section):
    """Where dbsay may connect to.

    With `enabled` off, any address and port will do. That is for a program that only its own
    operator gives connection strings to, never for a server that takes them from users.
    """

    enabled: bool = True
    allow_cidrs: tuple[str, ...] = ()
    allowed_ports: tuple[int, ...] = (5432, 6543, 3306, 27017)
    require_tls: bool = True
    ca_file: Path | None = None  # for servers with a private CA, such as Amazon RDS
    connect_timeout_s: int = 10


class DbSayConfig(Section):
    """Build it in code, or with `load()` from the environment and a TOML file."""

    read_dsn: SecretStr
    write_dsn: SecretStr | None = None  # None means writes are off
    llm: LLMConfig
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_batch_size: int = 64
    state_path: Path = Field(default_factory=lambda: Path("~/.dbsay").expanduser())
    budget: BudgetConfig = BudgetConfig()
    execution: ExecutionConfig = ExecutionConfig()
    ingestion: IngestionConfig = IngestionConfig()
    retrieval: RetrievalConfig = RetrievalConfig()
    egress: EgressConfig = EgressConfig()
    allow_insecure_read_credentials: bool = False
    dev_llm_cache: bool = False

    @classmethod
    def load(
        cls,
        file: Path | None = None,
        environment: Mapping[str, str] | None = None,
        **explicit: object,
    ) -> Self:
        """Combine explicit arguments, DBSAY_* variables and the TOML file, in that order.

        `DBSAY_READ_DSN` sets `read_dsn`, and `DBSAY_LLM__API_KEY` sets `api_key` in the `llm`
        section. Without `file`, dbsay.toml in the current folder is read if it exists. Raises
        ConfigError naming the settings that are missing or wrong, never their values.
        """
        variables = os.environ if environment is None else environment
        values = _merge(_merge(_from_file(file), _from_environment(cls, variables)), explicit)
        try:
            return cls.model_validate(values)
        except ValidationError as error:
            # Pydantic's own message quotes the values, and one of them may be a password.
            problems = "; ".join(
                f"{'.'.join(map(str, item['loc']))}: {item['msg']}"
                for item in error.errors(include_input=False, include_context=False)
            )
        raise ConfigError(
            f"the settings are incomplete or wrong. {problems}",
            hint=f"Set them in code, as {PREFIX}* variables, or in {DEFAULT_FILE}.",
        )


def _from_file(file: Path | None) -> dict[str, Any]:
    path = file or DEFAULT_FILE
    if not path.is_file():
        if file is None:
            return {}
        raise ConfigError(f"there is no settings file at {path}")
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        pass  # the parser's message can quote the line, and that line may hold a key
    raise ConfigError(f"{path} is not a valid TOML file")


def _from_environment(config: type[BaseModel], variables: Mapping[str, str]) -> dict[str, Any]:
    """Variables that name no setting at the top level are skipped: others use the prefix too."""
    values: dict[str, Any] = {}
    for name, text in variables.items():
        if not name.startswith(PREFIX) or not text:
            continue
        section, separator, key = name.removeprefix(PREFIX).lower().partition(SEPARATOR)
        if section not in config.model_fields:
            continue
        if separator:
            values.setdefault(section, {})[key] = _parse(text)
        elif section not in SECTIONS:
            values[section] = text
    return values


def _parse(text: str) -> object:
    """Lists are written as JSON: DBSAY_EGRESS__ALLOW_CIDRS='["10.0.0.0/8"]'."""
    if text.startswith("["):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text  # validation reports it with the setting's name
    return text


SECTIONS = frozenset({"llm", "budget", "execution", "ingestion", "retrieval", "egress"})


def _merge(low: Mapping[str, Any], high: Mapping[str, Any]) -> dict[str, Any]:
    merged = dict(low)
    for key, value in high.items():
        current = merged.get(key)
        if isinstance(current, Mapping) and isinstance(value, Mapping):
            merged[key] = _merge(current, value)
        else:
            merged[key] = value
    return merged
