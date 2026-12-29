"""API settings, read from DBSAY_API_* environment variables."""

import os
from collections.abc import Mapping
from typing import Literal, Self

from dbsay.config import EgressConfig, LLMConfig
from dbsay.errors import ConfigError
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, model_validator

PREFIX = "DBSAY_API_"


class ApiSettings(BaseModel):
    """Settings of the API process. Secrets are SecretStr, so they stay out of repr and logs.

    `cors_origins` is empty by default: the dashboard calls the API on its own origin
    (ADR 0005). `test_login` turns on the sign-in used by end-to-end tests and is refused in
    production. Without `redis_url`, jobs run in a thread pool inside the API process.

    `egress_*` limit where a single-process setup connects; the executor reads the same
    variables. `refuse_insecure_credentials` turns the warning about a read credential that can
    change data into a refusal (PRD section 4).

    Limits on questions: a token bucket per member and per client address (`questions_per_minute_*`,
    which is also the burst), and a daily budget per workspace (`daily_*`, reset at midnight UTC).
    Typed SQL (`sql_per_minute_*`) has buckets of its own and spends no question.
    So do charts (`charts_per_minute_*`): opening one dashboard runs eight or more.

    `mode="demo"` is the public demo: jobs and database access run in this process (no Redis),
    a workspace connects only to the sample database unless `allow_byodb`, model replies are
    kept in memory (`llm_cache_entries`), and each client address has a daily limit on
    questions, typed SQL and reading the sample.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    environment: Literal["development", "test", "production"] = "development"
    max_body_bytes: int = 64_000
    cors_origins: tuple[str, ...] = ()
    database_url: SecretStr | None = None
    jwt_secret: SecretStr | None = None
    session_minutes: int = 60
    github_client_id: str | None = None
    github_client_secret: SecretStr | None = None
    github_redirect_uri: str = "http://localhost:5173/api/v1/auth/github/callback"
    test_login: bool = False
    redis_url: SecretStr | None = None
    egress_allow_cidrs: tuple[str, ...] = ()
    egress_require_tls: bool = True
    refuse_insecure_credentials: bool = False
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None
    llm_small_model: str | None = None
    # Development and end-to-end tests only: answer questions from this file, no model calls.
    llm_replay_file: str | None = None
    questions_per_minute_user: int = Field(default=20, ge=1)
    questions_per_minute_address: int = Field(default=60, ge=1)
    sql_per_minute_user: int = Field(default=30, ge=1)
    sql_per_minute_address: int = Field(default=90, ge=1)
    charts_per_minute_user: int = Field(default=120, ge=1)
    charts_per_minute_address: int = Field(default=360, ge=1)
    daily_questions: int = Field(default=1_000, ge=1)
    daily_tokens: int = Field(default=5_000_000, ge=1)
    # Demo mode (LLD 21.3): one process, the sample database only, limits per address.
    mode: Literal["full", "demo"] = "full"
    allow_byodb: bool = False
    sample_name: str = Field(default="Pagila (sample)", min_length=1, max_length=100)
    sample_read_dsn: SecretStr | None = None
    sample_write_dsn: SecretStr | None = None
    sample_schemas: tuple[str, ...] = ("public", "sandbox")
    # Questions hold commas, so this list is separated by semicolons.
    try_these: tuple[str, ...] = Field(
        default=(
            "How many films are in each category?",
            "Who are our top 5 customers by total amount paid?",
            "Show total payments per month with the change from the month before.",
            "Which 10 actors appear in the most films?",
        ),
        json_schema_extra={"separator": ";"},
    )
    demo_questions_per_day_address: int = Field(default=50, ge=1)
    demo_sql_per_day_address: int = Field(default=200, ge=1)
    demo_charts_per_day_address: int = Field(default=1_000, ge=1)
    demo_samples_per_day_address: int = Field(default=5, ge=1)
    llm_cache_entries: int = Field(default=2_000, ge=1)

    @model_validator(mode="after")
    def _safe_for_production(self) -> Self:
        if self.environment == "production" and self.test_login:
            raise ValueError("test_login can't be on in production")
        if self.environment == "production" and self.llm_replay_file:
            raise ValueError("llm_replay_file can't be set in production")
        if self.jwt_secret is not None and len(self.jwt_secret.get_secret_value()) < 32:
            raise ValueError("jwt_secret must be at least 32 characters")
        if self.mode == "demo" and self.sample_read_dsn is None:
            raise ValueError("demo mode needs sample_read_dsn")
        # Demo runs jobs and the executor in this process, and its limits are per process.
        if self.mode == "demo" and self.redis_url is not None:
            raise ValueError("demo mode runs in one process; unset redis_url")
        return self

    @property
    def demo(self) -> bool:
        return self.mode == "demo"

    def llm(self) -> LLMConfig | None:
        """The model for questions and descriptions; None unless URL, key and model are set."""
        if not (self.llm_base_url and self.llm_api_key and self.llm_model):
            return None
        return LLMConfig(
            base_url=self.llm_base_url,
            api_key=self.llm_api_key,
            model=self.llm_model,
            small_model=self.llm_small_model,
        )

    def egress(self) -> EgressConfig:
        return EgressConfig(
            allow_cidrs=self.egress_allow_cidrs, require_tls=self.egress_require_tls
        )

    @classmethod
    def from_environment(cls, environment: Mapping[str, str] | None = None) -> Self:
        """Read `DBSAY_API_<FIELD>`; a tuple field takes a comma-separated list.

        Raises ConfigError naming the settings that are wrong, never their values.
        """
        variables = os.environ if environment is None else environment
        values: dict[str, object] = {}
        for name, field in cls.model_fields.items():
            raw = variables.get(PREFIX + name.upper())
            # Empty is unset: compose writes `${X:-}` as an empty value, and an override file
            # can only clear a setting by making it empty.
            if not raw:
                continue
            is_list = field.annotation == tuple[str, ...]
            extra = field.json_schema_extra if isinstance(field.json_schema_extra, dict) else {}
            separator = str(extra.get("separator", ","))
            values[name] = (
                tuple(part.strip() for part in raw.split(separator) if part.strip())
                if is_list
                else raw
            )
        try:
            return cls.model_validate(values)
        except ValidationError as error:
            names = ", ".join(
                PREFIX + str(item["loc"][0]).upper() if item["loc"] else str(item["msg"])
                for item in error.errors(include_input=False)
            )
        raise ConfigError(f"these API settings are wrong: {names}")
