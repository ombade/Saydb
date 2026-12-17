"""Schema versions, chunks and vectors in one SQLite file (LLD 6.4 and 14.1)."""

import json
import re
import sqlite3
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import numpy as np

from dbsay.embeddings.base import Vectors
from dbsay.models import Chunk, Relationship, TableRecord

SCHEMA = """
create table if not exists schema_versions (
  id integer primary key autoincrement,
  connection_id text not null,
  status text not null,
  created_at text not null
);
create unique index if not exists one_active_version
  on schema_versions (connection_id) where status = 'active';
create table if not exists tables (
  version_id integer not null references schema_versions on delete cascade,
  ref text not null,
  struct_hash text not null,
  record text not null,
  primary key (version_id, ref)
);
create table if not exists relationships (
  version_id integer not null references schema_versions on delete cascade,
  record text not null
);
create table if not exists chunks (
  row integer primary key autoincrement,
  version_id integer not null references schema_versions on delete cascade,
  id text not null,
  kind text not null,
  ref text not null,
  text text not null,
  model text not null,
  embedding blob not null,
  unique (version_id, id)
);
create index if not exists chunks_by_text on chunks (text, model);
create virtual table if not exists chunks_fts using fts5 (text, tokenize = 'porter unicode61');
create trigger if not exists chunks_added after insert on chunks
begin insert into chunks_fts (rowid, text) values (new.row, new.text); end;
create trigger if not exists chunks_removed after delete on chunks
begin delete from chunks_fts where rowid = old.row; end;
"""

Status = Literal["building", "active", "retired"]


@dataclass(frozen=True)
class ScoredChunk:
    """Higher scores are better, but vector and keyword scores can't be compared."""

    chunk: Chunk
    score: float


class SqliteStore:
    """Keeps one connection open. Use it from one thread."""

    def __init__(self, path: Path | None) -> None:
        """`path` None keeps everything in memory, for tests."""
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._database = sqlite3.connect(path or ":memory:", isolation_level=None)
        self._database.execute("pragma foreign_keys = on")
        self._database.executescript(SCHEMA)
        self._matrices: dict[tuple[int, str], tuple[list[Chunk], Vectors]] = {}

    def close(self) -> None:
        self._database.close()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        self._database.execute("begin immediate")
        try:
            yield self._database
        except BaseException:
            self._database.execute("rollback")
            raise
        self._database.execute("commit")

    # Versions

    def create_version(self, connection_id: str) -> int:
        with self._transaction() as database:
            cursor = database.execute(
                "insert into schema_versions (connection_id, status, created_at) values (?, ?, ?)",
                [connection_id, "building", datetime.now(UTC).isoformat()],
            )
        assert cursor.lastrowid is not None  # noqa: S101 - an insert always sets it
        return cursor.lastrowid

    def activate(self, version_id: int) -> None:
        """Make a version the active one and drop the others of its connection, in one step."""
        with self._transaction() as database:
            (connection_id,) = database.execute(
                "select connection_id from schema_versions where id = ?", [version_id]
            ).fetchone()
            database.execute(
                "delete from schema_versions where connection_id = ? and id <> ?",
                [connection_id, version_id],
            )
            database.execute(
                "update schema_versions set status = 'active' where id = ?", [version_id]
            )

    def active_version(self, connection_id: str) -> int | None:
        row = self._database.execute(
            "select id from schema_versions where connection_id = ? and status = 'active'",
            [connection_id],
        ).fetchone()
        return row[0] if row else None

    # Tables and relationships

    def save_tables(self, version_id: int, tables: Iterable[TableRecord]) -> None:
        """Add or replace the records, all or none."""
        rows = [
            (version_id, str(table.ref), table.struct_hash, table.model_dump_json(by_alias=True))
            for table in tables
        ]
        with self._transaction() as database:
            database.executemany(
                "insert or replace into tables (version_id, ref, struct_hash, record)"
                " values (?, ?, ?, ?)",
                rows,
            )

    def tables(self, version_id: int) -> list[TableRecord]:
        rows = self._database.execute(
            "select record from tables where version_id = ? order by ref", [version_id]
        )
        return [TableRecord.model_validate_json(record) for (record,) in rows]

    def known_tables(self, connection_id: str) -> dict[tuple[str, str], TableRecord]:
        """Return the newest record for each table name and structural hash, from any version.

        Unfinished versions count, so a run that was stopped continues where it was.
        """
        rows = self._database.execute(
            "select t.ref, t.struct_hash, t.record from tables t"
            " join schema_versions v on v.id = t.version_id"
            " where v.connection_id = ? order by v.id",
            [connection_id],
        )
        return {
            (ref, digest): TableRecord.model_validate_json(record) for ref, digest, record in rows
        }

    def save_relationships(self, version_id: int, links: Iterable[Relationship]) -> None:
        with self._transaction() as database:
            database.execute("delete from relationships where version_id = ?", [version_id])
            database.executemany(
                "insert into relationships (version_id, record) values (?, ?)",
                [(version_id, link.model_dump_json(by_alias=True)) for link in links],
            )

    def relationships(self, version_id: int) -> list[Relationship]:
        rows = self._database.execute(
            "select record from relationships where version_id = ?", [version_id]
        )
        return [Relationship.model_validate_json(record) for (record,) in rows]

    # Chunks

    def known_vectors(self, texts: Sequence[str], model: str) -> dict[str, Vectors]:
        """Return the vectors of texts that were embedded with this model before."""
        found = {}
        for text in texts:
            row = self._database.execute(
                "select embedding from chunks where text = ? and model = ? limit 1", [text, model]
            ).fetchone()
            if row:
                found[text] = np.frombuffer(row[0], dtype=np.float32)
        return found

    def save_chunks(
        self, version_id: int, chunks: Sequence[Chunk], vectors: Vectors, model: str
    ) -> None:
        """Add chunks, replacing those with the same id."""
        rows = [
            (version_id, c.id, c.kind, c.ref, c.text, model, vector.astype(np.float32).tobytes())
            for c, vector in zip(chunks, vectors, strict=True)
        ]
        with self._transaction() as database:
            database.executemany(
                "delete from chunks where version_id = ? and id = ?", [row[:2] for row in rows]
            )
            database.executemany(
                "insert into chunks (version_id, id, kind, ref, text, model, embedding)"
                " values (?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        self._matrices.clear()

    def vector_search(
        self, version_id: int, query: Vectors, k: int, kinds: Iterable[str]
    ) -> list[ScoredChunk]:
        """Compare the query with every chunk. A few thousand rows take about a millisecond."""
        wanted = set(kinds)
        scored: list[ScoredChunk] = []
        for kind in sorted(wanted):
            chunks, matrix = self._matrix(version_id, kind)
            if chunks:
                scores = matrix @ query
                best = np.argsort(-scores, kind="stable")[:k]
                scored += [ScoredChunk(chunks[index], float(scores[index])) for index in best]
        return sorted(scored, key=lambda item: -item.score)[:k]

    def keyword_search(
        self, version_id: int, query: str, k: int, kinds: Iterable[str]
    ) -> list[ScoredChunk]:
        """Find chunks with any of the words, best BM25 score first."""
        words = list(dict.fromkeys(re.findall(r"\w+", query.lower().replace("_", " "))))
        wanted = json.dumps(sorted(set(kinds)))
        if not words:
            return []
        rows = self._database.execute(
            "select c.id, c.kind, c.ref, c.text, -bm25(chunks_fts) from chunks_fts"
            " join chunks c on c.row = chunks_fts.rowid"
            " where chunks_fts match ? and c.version_id = ?"
            " and c.kind in (select value from json_each(?))"
            " order by bm25(chunks_fts), c.id limit ?",
            # Each word is quoted, so AND, NEAR or * in a question are plain words.
            [" OR ".join(f'"{word}"' for word in words), version_id, wanted, k],
        )
        return [
            ScoredChunk(Chunk(id=id_, kind=kind, ref=ref, text=text), score)
            for id_, kind, ref, text, score in rows
        ]

    def _matrix(self, version_id: int, kind: str) -> tuple[list[Chunk], Vectors]:
        key = (version_id, kind)
        if key not in self._matrices:
            rows = self._database.execute(
                "select id, kind, ref, text, embedding from chunks"
                " where version_id = ? and kind = ? order by id",
                [version_id, kind],
            ).fetchall()
            chunks = [
                Chunk(id=i, kind=kind_, ref=ref, text=text) for i, kind_, ref, text, _ in rows
            ]
            vectors = [np.frombuffer(row[4], dtype=np.float32) for row in rows]
            self._matrices[key] = chunks, np.stack(vectors) if vectors else np.empty((0, 0), "f4")
        return self._matrices[key]
