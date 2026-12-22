"""API settings, read from DBSAY_API_* environment variables."""

import os
from collections.abc import Mapping
from typing import Self

from dbsay.errors import ConfigError
from pydantic import BaseModel, ConfigDict, ValidationError

PREFIX = "DBSAY_API_"


class ApiSettings(BaseModel):
    """`max_body_bytes` caps a request body; a question or a DSN is far smaller."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    environment: str = "development"
    max_body_bytes: int = 64_000
    cors_origins: tuple[str, ...] = ("http://localhost:3000",)

    @classmethod
    def from_environment(cls, environment: Mapping[str, str] | None = None) -> Self:
        """Read `DBSAY_API_<FIELD>`; a tuple field takes a comma-separated list.

        Raises ConfigError naming the settings that are wrong, never their values.
        """
        variables = os.environ if environment is None else environment
        values: dict[str, object] = {}
        for name, field in cls.model_fields.items():
            raw = variables.get(PREFIX + name.upper())
            if raw is None:
                continue
            is_list = field.annotation == tuple[str, ...]
            values[name] = (
                tuple(part.strip() for part in raw.split(",") if part.strip()) if is_list else raw
            )
        try:
            return cls.model_validate(values)
        except ValidationError as error:
            names = ", ".join(PREFIX + str(item["loc"][0]).upper() for item in error.errors())
        raise ConfigError(f"these API settings are wrong: {names}")
