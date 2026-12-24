"""Replies on disk, so that running a notebook or an eval again costs nothing (LLD 13.4)."""

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from dbsay.llm.base import LLMClient, LLMResponse, Message, ToolSpec, prompts_used
from dbsay.llm.budget import QuestionBudget

CACHE_DIRECTORY = Path.home() / ".cache" / "dbsay" / "llm"


def cache_key(
    identity: dict[str, Any],
    messages: list[Message],
    tools: list[ToolSpec] | None,
    response_schema: type[BaseModel] | None,
    model: str | None,
) -> str:
    """A hash of everything that decides the reply: the client, the model, the messages, the
    tools and the reply schema. Prompt names are left out; their text is in the messages."""
    parts = {
        **identity,
        "model": model or identity.get("model"),
        "messages": [message.model_dump(exclude={"prompt"}) for message in messages],
        "tools": [tool.model_dump() for tool in tools or []],
        # The schema itself, not its name: an old reply may not fit a changed schema.
        "schema": response_schema.model_json_schema() if response_schema else None,
    }
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def replay(
    stored: LLMResponse,
    messages: list[Message],
    budget: QuestionBudget,
    response_schema: type[BaseModel] | None,
) -> LLMResponse:
    """A stored reply as if the model had just given it. It counts against the budget like the
    original call, so a question takes the same path through the pipeline either way."""
    for _ in range(stored.llm_calls):
        budget.charge_llm_call()
    budget.add_tokens(stored.input_tokens, stored.output_tokens, stored.latency_ms)
    parsed = None
    if response_schema is not None and not stored.tool_calls:
        parsed = response_schema.model_validate_json(stored.text)
    return stored.model_copy(
        update={"cached": True, "parsed": parsed, "prompts": prompts_used(messages)}
    )


class CachedLLMClient:
    """Wraps a client. Development only: the files hold the model's replies in plain text.

    A hit counts against the budget like the original call, so that a second run takes the same
    path through the pipeline as the first. Failures aren't stored.
    """

    def __init__(self, client: LLMClient, directory: Path = CACHE_DIRECTORY) -> None:
        self._client = client
        self._directory = directory
        self.hits = 0
        self.misses = 0

    @property
    def identity(self) -> dict[str, Any]:
        return self._client.identity

    def complete(
        self,
        messages: list[Message],
        *,
        budget: QuestionBudget,
        tools: list[ToolSpec] | None = None,
        response_schema: type[BaseModel] | None = None,
        model: str | None = None,
    ) -> LLMResponse:
        key = cache_key(self._client.identity, messages, tools, response_schema, model)
        path = self._directory / f"{key}.json"
        if path.exists():
            self.hits += 1
            stored = LLMResponse.model_validate_json(path.read_text())
            return replay(stored, messages, budget, response_schema)
        self.misses += 1
        response = self._client.complete(
            messages, budget=budget, tools=tools, response_schema=response_schema, model=model
        )
        self._store(path, response)
        return response

    def _store(self, path: Path, response: LLMResponse) -> None:
        self._directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Renaming is atomic, so a run that is stopped halfway never leaves half a file.
        with tempfile.NamedTemporaryFile("w", dir=self._directory, delete=False) as file:
            file.write(response.model_dump_json(exclude={"parsed"}, indent=1))
        os.replace(file.name, path)
