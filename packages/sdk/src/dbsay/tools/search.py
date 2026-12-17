"""Keyword ranking for the small libraries the tools search."""

import re
from collections import Counter
from collections.abc import Callable, Sequence
from math import log

# Takes a query and texts. Returns the positions of the texts that fit, best first, and leaves
# out those that don't, so a ranker based on embeddings sets its own threshold.
Ranker = Callable[[str, Sequence[str]], Sequence[int]]

WORD = re.compile(r"[a-z0-9]+")
STOP_WORDS = frozenset(
    WORD.findall(
        "a an and are as at be by do does each for from get give has have how i in is it its me my"
        " of on or per query show sql that the their them there these this to use using was what"
        " when where which who with"
    )
)


def words(text: str) -> list[str]:
    """Lowercase words without the common ones. A plural s is dropped."""
    found = (word for word in WORD.findall(text.lower()) if word not in STOP_WORDS)
    return [word[:-1] if len(word) > 3 and word[-1] == "s" != word[-2] else word for word in found]


def keyword_rank(query: str, texts: Sequence[str]) -> list[int]:
    """Rank by shared words. A word that few texts have counts more."""
    documents = [set(words(text)) for text in texts]
    frequency = Counter(word for document in documents for word in document)
    wanted = set(words(query))
    scores = [
        # Sorted, because adding floats in another order can change a tie.
        sum(log(1 + len(texts) / frequency[word]) for word in sorted(wanted & document))
        for document in documents
    ]
    ranked = sorted(range(len(texts)), key=lambda position: -scores[position])
    return [position for position in ranked if scores[position] > 0]
