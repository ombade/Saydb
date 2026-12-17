"""Turn text into vectors (LLD 6.3)."""

from typing import Protocol

import numpy as np
from numpy.typing import NDArray

Vectors = NDArray[np.float32]


class Embedder(Protocol):
    """All vectors have length 1, so the dot product is the cosine similarity."""

    @property
    def model_name(self) -> str: ...

    def embed_documents(self, texts: list[str]) -> Vectors:
        """Return one row per text."""
        ...

    def embed_query(self, text: str) -> Vectors: ...
