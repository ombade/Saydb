"""The executor's pieces that need no queue and no database: the message format, the schema
snapshot and its replay, and the second guard check."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from dbsay.adapters.base import ReadResult
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.errors import ConnectionFailed, GuardRejected, QueryFailed, WriteConflict
from dbsay.guard import GuardContext, TableRef
from dbsay.ingestion.hashing import structural_hash
from dbsay.ingestion.pipeline import ingest
from dbsay.models import ForeignKey, RawColumn, RawTable
from dbsay.store.sqlite import SqliteStateStore
from dbsay_api.credentials import SealedConnection
from dbsay_api.worker import executor, wire
from dbsay_api.worker.celery_app import WorkerContext
from dbsay_api.worker.snapshot import (
    NOT_RECORDED,
    SnapshotOptions,
    SnapshotSource,
    record_snapshot,
)

FILM = TableRef(schema="public", name="film")
LANGUAGE = TableRef(schema="public", name="language")


def table(ref: TableRef, *columns: str, **fields: Any) -> RawTable:
    return RawTable(
        ref=ref,
        kind="table",
        columns=tuple(RawColumn(name=name, data_type="text", nullable=True) for name in columns),
        **fields,
    )


LANGUAGES = table(LANGUAGE, "language_id", "name", primary_key=("language_id",))
FILMS = table(
    FILM,
    "film_id",
    "rating",
    "language_id",
    "contact_email",
    primary_key=("film_id",),
    foreign_keys=(
        ForeignKey(columns=("language_id",), target=LANGUAGE, target_columns=("language_id",)),
    ),
)


class PagilaLikeSource:
    """Answers every read and remembers which ones were made."""

    def __init__(self, *tables: RawTable, refuse: str | None = None) -> None:
        self._tables = tables
        self._refuse = refuse
        self.values = self
        self.overlaps = self
        self.reads: list[str] = []

    def tables(self) -> tuple[RawTable, ...]:
        return self._tables

    def first_values(self, table: TableRef, column: str, limit: int) -> list[str]:
        self.reads.append(f"{table}.{column}")
        if table.name == self._refuse:
            raise QueryFailed(f'permission denied for table "{table.name}"', sqlstate="42501")
        return ["G", "PG"] if column == "rating" else ["1", "2"]

    def distinct_values(
        self, table: TableRef, column: str, limit: int, sample_rows: int
    ) -> tuple[list[str], int]:
        self.reads.append(f"{table}.{column} distinct")
        return (["G", "PG", "R"], 1000) if column == "rating" else (["1", "2"], 1000)

    def count_overlap(
        self, source: TableRef, column: str, target: TableRef, target_column: str
    ) -> tuple[int, int]:
        return 5, 5


def stored_tables(store: SqliteStateStore, connection: str) -> list[RawTable | Any]:
    version = store.active_version(connection)
    assert version is not None
    return sorted(store.tables(version), key=lambda record: str(record.ref))


def test_ingesting_a_replayed_snapshot_stores_what_a_direct_ingestion_stores():
    direct, replayed = SqliteStateStore(None), SqliteStateStore(None)
    ingest(PagilaLikeSource(FILMS, LANGUAGES), direct, FakeEmbedder(), "pagila")

    snapshot = record_snapshot(PagilaLikeSource(FILMS, LANGUAGES), set(), SnapshotOptions())
    ingest(SnapshotSource(snapshot), replayed, FakeEmbedder(), "pagila")

    assert stored_tables(replayed, "pagila") == stored_tables(direct, "pagila")
    assert direct.relationships(direct.active_version("pagila") or "") == replayed.relationships(
        replayed.active_version("pagila") or ""
    )


def test_a_snapshot_survives_the_trip_through_json():
    snapshot = record_snapshot(PagilaLikeSource(FILMS, LANGUAGES), set(), SnapshotOptions())

    sent = snapshot.model_dump(mode="json", by_alias=True)

    assert type(snapshot).model_validate(sent) == snapshot


def test_personal_columns_are_never_read():
    source = PagilaLikeSource(FILMS)

    record_snapshot(source, set(), SnapshotOptions())

    assert source.reads
    assert not [read for read in source.reads if "contact_email" in read]


def test_known_tables_are_not_read_again():
    source = PagilaLikeSource(FILMS, LANGUAGES)
    known = {(str(FILM), structural_hash(FILMS))}

    record_snapshot(source, known, SnapshotOptions())

    assert source.reads
    assert not [read for read in source.reads if read.startswith("public.film.")]


def test_nothing_is_read_with_sampling_off():
    source = PagilaLikeSource(FILMS, LANGUAGES)

    snapshot = record_snapshot(source, set(), SnapshotOptions(sample_values=False))

    assert source.reads == []
    assert len(snapshot.tables) == 2


def test_a_refused_read_is_replayed_as_the_same_refusal():
    snapshot = record_snapshot(
        PagilaLikeSource(FILMS, LANGUAGES, refuse="film"), set(), SnapshotOptions()
    )
    store = SqliteStateStore(None)

    report = ingest(SnapshotSource(snapshot), store, FakeEmbedder(), "pagila")

    assert report.failed == 1
    assert 'permission denied for table "film"' in report.problems[0]


def test_a_read_that_was_not_recorded_fails_instead_of_guessing():
    snapshot = record_snapshot(PagilaLikeSource(LANGUAGES), set(), SnapshotOptions())
    values = SnapshotSource(snapshot).values

    with pytest.raises(QueryFailed, match=NOT_RECORDED):
        values.first_values(FILM, "rating", 5)
    assert SnapshotSource(snapshot).overlaps.count_overlap(FILM, "x", LANGUAGE, "y") == (0, 0)


def context(**options: Any) -> GuardContext:
    return GuardContext(
        tables={FILM: {"film_id": "integer", "rating": "text"}},
        allowed_tables=frozenset({FILM}),
        primary_keys={FILM: ("film_id",)},
        default_schema="public",
        row_cap=200,
        **options,
    )


def test_a_guard_context_survives_the_trip():
    original = context(mode="read_write")

    assert wire.context_from_wire(wire.context_to_wire(original)) == original


def test_a_sealed_connection_survives_the_trip_and_hides_in_repr():
    sealed = SealedConnection("t1", "c1", "postgres", b"\x00key", b"\xffread", None)

    assert wire.sealed_from_wire(wire.sealed_to_wire(sealed)) == sealed
    assert "key" not in repr(sealed)


def test_row_values_are_sent_as_json_can_carry_them():
    result = ReadResult(
        columns=("amount", "paid", "day", "id", "raw", "tags"),
        rows=[
            (
                Decimal("2.99"),
                datetime(2022, 5, 25, tzinfo=UTC),
                date(2022, 5, 25),
                UUID(int=1),
                b"\x01\xff",
                ["a", 1],
            )
        ],
        truncated=False,
        elapsed_ms=3.5,
    )

    sent = wire.read_result_to_wire(result)

    assert sent["rows"][0][4] == "\\x01ff"
    assert wire.read_result_from_wire(sent).rows[0][:4] == result.rows[0][:4]


def test_errors_come_back_as_their_own_class():
    refused = QueryFailed('relation "flim" does not exist', sqlstate="42P01")

    with pytest.raises(QueryFailed) as raised:
        wire.unwrap(wire.failure(refused))
    assert raised.value.missing_object
    with pytest.raises(WriteConflict, match="rows changed"):
        wire.unwrap(wire.failure(WriteConflict("the rows changed")))


def test_an_unknown_error_class_comes_back_as_a_failed_connection():
    envelope = {"error": {"type": "os.system", "message": "no", "hint": None, "sqlstate": None}}

    with pytest.raises(ConnectionFailed):
        wire.unwrap(envelope)


def test_an_unexpected_error_keeps_only_its_type():
    planted = RuntimeError(
        "could not connect to postgresql://dbsay_read:hunter2@db/pagila"
    )  # gitleaks:allow

    with pytest.raises(ConnectionFailed) as raised:
        wire.unwrap(wire.unexpected(planted))
    assert "hunter2" not in raised.value.message
    assert "RuntimeError" in raised.value.message


def test_the_executor_refuses_sql_the_guard_refuses():
    with pytest.raises(GuardRejected, match="executor"):
        executor._checked("delete from film", wire.context_to_wire(context()), "read")


def test_the_executor_refuses_a_write_sent_as_a_read():
    guard = wire.context_to_wire(context(mode="read_write"))

    with pytest.raises(GuardRejected, match="write as a read"):
        executor._checked("update film set rating = 'G' where film_id = 1", guard, "read")


def test_the_executor_runs_what_its_own_check_wrote_out():
    guarded, _ = executor._checked(
        "select rating from film -- a comment", wire.context_to_wire(context()), "read"
    )

    assert "comment" not in guarded.sql
    assert "LIMIT" in guarded.sql.upper()


def test_an_executor_without_the_master_key_refuses_to_open_anything():
    class NoRedis:
        pass

    sealed = wire.sealed_to_wire(SealedConnection("t1", "c1", "postgres", b"k", b"r", None))
    envelope = executor.check_connection(WorkerContext(redis=NoRedis()), sealed)  # type: ignore[arg-type]

    assert envelope["error"]["type"] == "ConfigError"
    assert "master key" in envelope["error"]["message"]
