"""The SQLite store: the shared contract, then what only a file can do."""

import sqlite3
from pathlib import Path

import pytest
from contract.store_contract import Clock, MakeStore, StoreContract, request
from dbsay.errors import StateStoreFailed
from dbsay.store.sqlite import MIGRATIONS, SqliteStateStore
from dbsay.writes.models import WriteState

pytestmark = pytest.mark.unit


class TestInMemory(StoreContract):
    @pytest.fixture
    def make_store(self) -> MakeStore:
        return lambda clock: SqliteStateStore(None, clock)


class TestOnDisk(StoreContract):
    @pytest.fixture
    def make_store(self, tmp_path: Path) -> MakeStore:
        return lambda clock: SqliteStateStore(tmp_path / "state" / "dbsay.db", clock)


def test_the_file_is_private(tmp_path: Path):
    SqliteStateStore(tmp_path / "state" / "dbsay.db")
    assert (tmp_path / "state" / "dbsay.db").stat().st_mode & 0o077 == 0
    assert (tmp_path / "state").stat().st_mode & 0o077 == 0


def test_two_stores_on_one_file_let_one_writer_win(tmp_path: Path):
    path = tmp_path / "dbsay.db"
    first, second = SqliteStateStore(path, Clock()), SqliteStateStore(path, Clock())
    first.create_write(request(state=WriteState.APPROVED))
    wins = [
        store.transition_write("w1", WriteState.APPROVED, WriteState.EXECUTING, actor="x")
        for store in (first, second)
    ]
    assert wins == [True, False]


def test_the_audit_log_cannot_be_changed(tmp_path: Path):
    path = tmp_path / "dbsay.db"
    SqliteStateStore(path).create_write(request())
    with sqlite3.connect(path) as database:
        for sql in ("update audit_log set actor = 'x'", "delete from audit_log"):
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                database.execute(sql)


def test_a_new_migration_runs_once_on_an_existing_file(tmp_path: Path):
    path = tmp_path / "dbsay.db"
    store = SqliteStateStore(path)
    store.create_version("shop")
    store.close()
    added = "create table notes (text text);\ninsert into notes values ('once');\n"
    for _ in range(2):
        SqliteStateStore(path, migrations=(*MIGRATIONS, added)).close()
    with sqlite3.connect(path) as database:
        assert database.execute("select count(*) from notes").fetchone() == (1,)
        assert database.execute("pragma user_version").fetchone() == (2,)
    assert SqliteStateStore(path, migrations=(*MIGRATIONS, added)).active_version("shop") is None


def test_a_file_from_a_newer_version_is_refused(tmp_path: Path):
    path = tmp_path / "dbsay.db"
    SqliteStateStore(path, migrations=(*MIGRATIONS, "create table later (x int);")).close()
    with pytest.raises(StateStoreFailed, match="newer version"):
        SqliteStateStore(path)


def test_a_failed_migration_leaves_the_file_as_it_was(tmp_path: Path):
    path = tmp_path / "dbsay.db"
    SqliteStateStore(path).close()
    broken = "create table half (x int);\nthis is not sql;\n"
    with pytest.raises(StateStoreFailed):
        SqliteStateStore(path, migrations=(*MIGRATIONS, broken))
    with sqlite3.connect(path) as database:
        assert database.execute("pragma user_version").fetchone() == (1,)
        tables = database.execute("select name from sqlite_master where name = 'half'")
        assert tables.fetchall() == []


def test_a_closed_store_reports_its_own_error(tmp_path: Path):
    store = SqliteStateStore(tmp_path / "dbsay.db")
    store.close()
    with pytest.raises(StateStoreFailed):
        store.active_version("shop")
    with pytest.raises(StateStoreFailed):
        store.create_version("shop")


def test_a_folder_that_cannot_be_written_is_reported(tmp_path: Path):
    blocked = tmp_path / "file"
    blocked.write_text("")
    with pytest.raises(StateStoreFailed, match="can't be opened"):
        SqliteStateStore(blocked / "dbsay.db")
