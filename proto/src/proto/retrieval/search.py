"""Pick the tables a question is about (LLD 9.3)."""

import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from math import sqrt
from typing import Literal

from proto.embed import Embedder
from proto.guard.models import TableRef
from proto.ingest.models import Relationship, TableRecord
from proto.ingest.pii import words
from proto.retrieval.joinpaths import find_join_paths
from proto.store import ScoredChunk, SqliteStore

TABLE_KINDS = ("table", "column")
Method = Literal["vector", "keyword"]
STOP_WORDS = frozenset(
    """
    a all an and any are as at be by can did do does for from give had has have how i in is
    it list many me much of on or our out per please show tell that the their them there
    they this to us was we were what when where which who with you your
    """.split()  # noqa: SIM905 - easier to read than 70 quoted words
)


@dataclass(frozen=True)
class RetrievalConfig:
    top_k_tables: int = 10
    candidates_per_method: int = 30
    rrf_k: int = 60
    exact_boost: float = 0.05
    # How much of its score a table passes to the tables it has a key to or from, and how many
    # times. "customers in Japan" finds customer and country; address and city are in between.
    link_spread: float = 1.0
    link_steps: int = 3
    # The best hits of the search itself always stay. Without this, a table that matches perfectly
    # but has no keys loses to weak matches that have many.
    keep_best: int = 3
    max_bridge_tables: int = 5
    hub_penalty: float = 0.5
    methods: tuple[Method, ...] = ("vector", "keyword")


@dataclass(frozen=True)
class RetrievedTables:
    """`seeds` are what the search found, best first. `bridges` connect them."""

    seeds: tuple[TableRecord, ...]
    bridges: tuple[TableRecord, ...]
    relationships: tuple[Relationship, ...]
    scores: Mapping[str, float] = field(default_factory=dict)  # every candidate, for the trace

    @property
    def tables(self) -> tuple[TableRecord, ...]:
        return (*self.seeds, *self.bridges)


class Retriever:
    """Searches one version of a schema, which it reads into memory once."""

    def __init__(
        self,
        store: SqliteStore,
        version: int,
        embedder: Embedder,
        config: RetrievalConfig | None = None,
    ) -> None:
        self._store = store
        self._version = version
        self._embedder = embedder
        self._config = config or RetrievalConfig()
        self._tables = {str(table.ref): table for table in store.tables(version)}
        self._links = store.relationships(version)

    def retrieve(
        self,
        question: str,
        allowed_tables: frozenset[TableRef] | None = None,
        needed: Iterable[TableRef] = (),
    ) -> RetrievedTables:
        """Return the best tables and what connects them, with the `needed` ones first.

        A table outside `allowed_tables` has no effect on the result: it isn't scored, doesn't
        take up a place, and is never a bridge.
        """
        permitted = {
            name: table
            for name, table in self._tables.items()
            if allowed_tables is None or table.ref in allowed_tables
        }
        found = self._scores(question, permitted)
        scores = self._spread(found, permitted)
        wanted = [str(table) for table in needed if str(table) in permitted]
        ranked = dict.fromkeys(
            wanted + _best_first(found)[: self._config.keep_best] + _best_first(scores)
        )
        seeds = [permitted[name] for name in list(ranked)[: self._config.top_k_tables]]
        visible = {table.ref for table in permitted.values()}
        paths = find_join_paths(
            [link for link in self._links if link.source in visible and link.target in visible],
            [table.ref for table in seeds],
            max_bridge_tables=self._config.max_bridge_tables,
            hub_penalty=self._config.hub_penalty,
        )
        chosen = {table.ref for table in seeds} | set(paths.bridges)
        return RetrievedTables(
            seeds=tuple(seeds),
            bridges=tuple(permitted[str(ref)] for ref in paths.bridges),
            relationships=tuple(
                link
                for link in self._links
                if link.source in chosen and link.target in chosen and link.confirmed is not False
            ),
            scores=scores,
        )

    def _scores(self, question: str, permitted: Mapping[str, TableRecord]) -> dict[str, float]:
        """Reciprocal rank fusion of the searches, plus a boost for names in the question."""
        config = self._config
        # With a restricted caller, the best chunks may all be hidden ones. So look at all of them.
        everything = len(permitted) < len(self._tables)
        limit = 1_000_000 if everything else config.candidates_per_method
        scores: dict[str, float] = defaultdict(float)
        for method in config.methods:
            hits = self._searches()[method](question, limit)
            names = (hit.chunk.ref for hit in hits if hit.chunk.ref in permitted)
            # A table counts once per method, at the rank of its best chunk.
            ranked = list(dict.fromkeys(names))[: config.candidates_per_method]
            for rank, name in enumerate(ranked, start=1):
                scores[name] += 1 / (config.rrf_k + rank)
        if config.exact_boost:
            for name in _named_tables(question, permitted.values()):
                scores[name] += config.exact_boost
        return dict(scores)

    def _spread(
        self, found: Mapping[str, float], permitted: Mapping[str, TableRecord]
    ) -> dict[str, float]:
        """Pass scores along the links. A table with many links passes on and receives less."""
        neighbours: dict[str, set[str]] = defaultdict(set)
        for link in self._links:
            source, target = str(link.source), str(link.target)
            if link.confirmed is False or source == target:
                continue
            if source in permitted and target in permitted:
                neighbours[source].add(target)
                neighbours[target].add(source)
        scores = dict(found)
        for _ in range(self._config.link_steps if self._config.link_spread else 0):
            spread = defaultdict(float, found)
            for name, score in scores.items():
                for other in neighbours[name]:
                    share = sqrt(len(neighbours[name]) * len(neighbours[other]))
                    spread[other] += self._config.link_spread * score / share
            scores = dict(spread)
        return scores

    def _searches(self) -> dict[Method, Callable[[str, int], list[ScoredChunk]]]:
        return {
            "vector": lambda text, limit: self._store.vector_search(
                self._version, self._embedder.embed_query(text), limit, TABLE_KINDS
            ),
            "keyword": lambda text, limit: self._store.keyword_search(
                self._version, keywords(text), limit, TABLE_KINDS
            ),
        }


def _best_first(scores: Mapping[str, float]) -> list[str]:
    return sorted(scores, key=lambda name: (-scores[name], name))


def keywords(question: str) -> str:
    """Drop words that say nothing about the subject. Keeps the question if nothing is left."""
    kept = [word for word in re.findall(r"\w+", question.lower()) if word not in STOP_WORDS]
    return " ".join(kept) or question


def _named_tables(question: str, tables: Iterable[TableRecord]) -> list[str]:
    """Return the tables whose whole name is in the question, in singular or plural."""
    asked = " ".join(_singular(word) for word in re.findall(r"[^\W_]+", question.lower()))
    return [
        str(table.ref)
        for table in tables
        if re.search(rf"\b{' '.join(map(_singular, words(table.ref.name)))}\b", asked)
    ]


def _singular(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    return word[:-1] if word.endswith("s") and not word.endswith("ss") and len(word) > 3 else word
