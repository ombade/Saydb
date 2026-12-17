"""Stand-ins for tests that must not load a model or touch a database."""

import re
import zlib

import numpy as np

from proto.embed import Vectors


class FakeEmbedder:
    """Texts that share words get similar vectors. Counts what it embeds."""

    model_name = "fake"

    def __init__(self, dimensions: int = 256) -> None:
        self._dimensions = dimensions
        self.embedded: list[str] = []

    def embed_documents(self, texts: list[str]) -> Vectors:
        self.embedded += texts
        if not texts:
            return np.empty((0, self._dimensions), dtype=np.float32)
        return np.stack([self.embed_query(text) for text in texts])

    def embed_query(self, text: str) -> Vectors:
        vector = np.zeros(self._dimensions, dtype=np.float32)
        for word in re.findall(r"[^\W_]+", text.lower()):
            vector[zlib.crc32(word.encode()) % self._dimensions] += 1
        length = float(np.linalg.norm(vector))
        result: Vectors = vector / length if length else vector
        return result
