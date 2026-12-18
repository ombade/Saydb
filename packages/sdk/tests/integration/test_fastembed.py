"""The real embedding model: downloaded once into a cache folder, then used offline."""

import numpy as np
import pytest
from dbsay.embeddings import FastEmbedder

pytestmark = [pytest.mark.integration, pytest.mark.slow]


def test_vectors_have_the_model_dimension_and_length_one():
    embedder = FastEmbedder(batch_size=2)
    documents = embedder.embed_documents(["rental of a film", "payment by a customer", "staff"])
    query = embedder.embed_query("which films were rented")
    assert documents.shape == (3, 384)
    assert query.shape == (384,)
    assert documents.dtype == query.dtype == np.float32
    assert np.allclose(np.linalg.norm(documents, axis=1), 1, atol=1e-5)
    assert np.isclose(np.linalg.norm(query), 1, atol=1e-5)
    assert int(np.argmax(documents @ query)) == 0
    assert embedder.embed_documents([]).shape[0] == 0
