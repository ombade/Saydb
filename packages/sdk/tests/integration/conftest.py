"""Shared setup for running user-facing code (README, examples) against the local Pagila."""

from collections.abc import Callable
from pathlib import Path

import pytest
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.evals.local import load_settings
from dbsay.llm import FakeLLMClient

UseModel = Callable[[FakeLLMClient], None]


@pytest.fixture
def pagila_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> UseModel:
    """Point `DbSay.connect()` at the local Pagila through DBSAY_* variables.

    Unit and integration tests never call a real model, so the client gets the fake model the
    test passes in, and the hash embedder. Everything else is real: settings from the
    environment, the egress guard, the privilege check, ingestion, the guard and execution.
    """
    settings = load_settings()
    password = settings.passwords["read"]
    port = settings.ports["pagila"]
    variables = {
        "DBSAY_READ_DSN": f"postgresql://dbsay_read:{password}@127.0.0.1:{port}/pagila",
        "DBSAY_LLM__BASE_URL": "https://llm.example/v1",
        "DBSAY_LLM__API_KEY": "unused",
        "DBSAY_LLM__MODEL": "scripted",
        "DBSAY_STATE_PATH": str(tmp_path),
        "DBSAY_INGESTION__DESCRIBE_TABLES": "false",
        "DBSAY_EGRESS__ENABLED": "false",  # the local database is on loopback
        "DBSAY_EGRESS__REQUIRE_TLS": "false",  # and has no certificate
    }
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(tmp_path)  # no dbsay.toml here
    monkeypatch.setattr("dbsay.client._embedder", lambda _: FakeEmbedder())

    def use(model: FakeLLMClient) -> None:
        monkeypatch.setattr("dbsay.client._llm_client", lambda _: model)

    return use
