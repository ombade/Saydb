"""Vectors made on this machine. The text is sent nowhere; only the model is downloaded."""

from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from dbsay.embeddings.base import Vectors

if TYPE_CHECKING:
    from fastembed import TextEmbedding

MODEL_DIRECTORY = Path.home() / ".cache" / "fastembed"


class FastEmbedder:
    """Downloads the model (about 70 MB) on first use and keeps it outside the repository."""

    def __init__(
        self,
        model_name: str = "BAAI/bge-small-en-v1.5",
        directory: Path = MODEL_DIRECTORY,
        batch_size: int = 64,
    ) -> None:
        self._model_name = model_name
        self._directory = directory
        self._batch_size = batch_size
        self._model: TextEmbedding | None = None

    @property
    def model_name(self) -> str:
        return self._model_name

    def embed_documents(self, texts: list[str]) -> Vectors:
        if not texts:
            return np.empty((0, 0), dtype=np.float32)
        return _unit(
            np.array(list(self._loaded().embed(texts, self._batch_size)), dtype=np.float32)
        )

    def embed_query(self, text: str) -> Vectors:
        # query_embed adds the instruction that bge models expect in front of a search query.
        vector: Vectors = _unit(np.array(list(self._loaded().query_embed(text)), np.float32))[0]
        return vector

    def _loaded(self) -> "TextEmbedding":
        if self._model is None:
            # Importing it loads the ONNX runtime, which takes a second. Most commands don't embed.
            from fastembed import TextEmbedding

            self._model = TextEmbedding(self._model_name, cache_dir=str(self._directory))
        return self._model


def _unit(vectors: Vectors) -> Vectors:
    lengths = np.linalg.norm(vectors, axis=1, keepdims=True)
    result: Vectors = (vectors / np.maximum(lengths, 1e-12)).astype(np.float32)
    return result
