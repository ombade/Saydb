"""Check that no verified query gives away an eval question."""

from collections.abc import Sequence

from dbsay.embeddings.base import Embedder

from proto.evals.models import Question, VerifiedQuery

MAX_SIMILARITY = 0.9


def find_leaks(
    embedder: Embedder,
    queries: Sequence[VerifiedQuery],
    questions: Sequence[Question],
    limit: float = MAX_SIMILARITY,
) -> list[tuple[str, str, float]]:
    """Return (verified query, eval question, cosine similarity) for pairs that are too alike."""
    if not queries or not questions:
        return []
    left = embedder.embed_documents([query.question for query in queries])
    right = embedder.embed_documents([question.question for question in questions])
    scores = left @ right.T
    return [
        (query.id, question.id, float(scores[row, column]))
        for row, query in enumerate(queries)
        for column, question in enumerate(questions)
        if scores[row, column] > limit
    ]
