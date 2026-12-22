"""The stand-ins other tests rely on must behave like the real thing where it matters."""

import numpy as np
import pytest
from dbsay.config import BudgetConfig
from dbsay.embeddings import Embedder, FakeEmbedder
from dbsay.errors import BudgetExceeded
from dbsay.llm import FakeLLMClient, LLMClient, LLMResponse, Message, QuestionBudget
from pydantic import BaseModel, ValidationError

pytestmark = pytest.mark.unit


def test_the_fake_embedder_is_deterministic_and_normalised():
    embedder: Embedder = FakeEmbedder()
    vectors = embedder.embed_documents(["film rental", "Film  RENTAL!", "staff"])
    assert vectors.shape == (3, 256)
    assert vectors.dtype == np.float32
    assert np.allclose(np.linalg.norm(vectors, axis=1), 1)
    assert np.allclose(vectors[0], vectors[1])
    assert vectors[0] @ vectors[2] < vectors[0] @ vectors[1]
    assert np.allclose(FakeEmbedder().embed_query("film rental"), vectors[0])


def test_the_fake_embedder_handles_nothing_and_counts_what_it_embedded():
    embedder = FakeEmbedder(dimensions=8)
    assert embedder.embed_documents([]).shape == (0, 8)
    assert not embedder.embed_query("...").any()
    embedder.embed_documents(["a", "b"])
    assert embedder.embedded == ["a", "b"]


class Reply(BaseModel):
    answer: int


def test_the_fake_client_replays_in_order_and_checks_schemas():
    client: LLMClient = FakeLLMClient(
        ['{"answer": 4}', LLMResponse(text="plain", input_tokens=7), '{"wrong": 1}']
    )
    budget = QuestionBudget()
    message = Message(role="user", content="2 + 2?", prompt="maths.v1")
    first = client.complete([message], budget=budget, response_schema=Reply)
    assert first.parsed == Reply(answer=4)
    assert first.prompts == ("maths.v1",)
    assert client.complete([message], budget=budget).text == "plain"
    assert budget.input_tokens == 7
    with pytest.raises(ValidationError):
        client.complete([message], budget=budget, response_schema=Reply)
    with pytest.raises(AssertionError, match="unexpected model call number 4"):
        client.complete([message], budget=budget)


def test_the_fake_client_raises_what_it_is_given_and_respects_the_budget():
    client = FakeLLMClient([TimeoutError("slow"), "never"])
    budget = QuestionBudget(BudgetConfig(max_llm_calls_per_question=1))
    with pytest.raises(TimeoutError):
        client.complete([], budget=budget)
    with pytest.raises(BudgetExceeded):
        client.complete([], budget=budget)
    assert len(client.requests) == 1
