"""Turn text into vectors on this machine. Nothing is sent anywhere (LLD 6.3)."""

from pathlib import Path
from typing import Protocol

import numpy as np
from fastembed import TextEmbedding
from numpy.typing import NDArray

Vectors = NDArray[np.float32]
MODEL_DIRECTORY = Path.home() / ".cache" / "fastembed"


class Embedder(Protocol):
    """All vectors have length 1, so the dot product is the cosine similarity."""

    @property
    def model_name(self) -> str: ...

    def embed_documents(self, texts: list[str]) -> Vectors:
        """Return one row per text."""
        ...

    def embed_query(self, text: str) -> Vectors: ...


class FastEmbedder:
    """Downloads the model (about 70 MB) on first use and keeps it outside the repository."""

    def __init__(
        self, model_name: str = "BAAI/bge-small-en-v1.5", directory: Path = MODEL_DIRECTORY
    ) -> None:
        self._model_name = model_name
        self._directory = directory
        self._model: TextEmbedding | None = None

    @property
    def model_name(self) -> str:
        return self._model_name

    def embed_documents(self, texts: list[str]) -> Vectors:
        if not texts:
            return np.empty((0, 0), dtype=np.float32)
        return _unit(np.array(list(self._loaded().embed(texts)), dtype=np.float32))

    def embed_query(self, text: str) -> Vectors:
        # query_embed adds the instruction that bge models expect in front of a search query.
        return _unit(np.array(list(self._loaded().query_embed(text)), dtype=np.float32))[0]

    def _loaded(self) -> TextEmbedding:
        if self._model is None:
            self._model = TextEmbedding(self._model_name, cache_dir=str(self._directory))
        return self._model


def _unit(vectors: Vectors) -> Vectors:
    lengths = np.linalg.norm(vectors, axis=1, keepdims=True)
    result: Vectors = (vectors / np.maximum(lengths, 1e-12)).astype(np.float32)
    return result
