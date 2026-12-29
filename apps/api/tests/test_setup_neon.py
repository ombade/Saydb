"""The parts of scripts/setup_neon.py that need no database."""

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[3] / "scripts/setup_neon.py"
spec = importlib.util.spec_from_file_location("setup_neon", SCRIPT)
assert spec is not None
assert spec.loader is not None
setup_neon = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup_neon)

ADMIN = "postgresql://neondb_owner:admin-secret@ep-x.neon.tech/neondb?sslmode=require"


def test_an_address_keeps_the_host_and_drops_the_owner_login():
    made = setup_neon.address(ADMIN, "dbsay_read", "p@ss", False)
    assert made == "postgresql://dbsay_read:p%40ss@ep-x.neon.tech/neondb?sslmode=require"
    assert setup_neon.address(ADMIN, "dbsay_app", "x", True).startswith("postgresql+psycopg://")


def test_addresses_are_written_once_and_never_printed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    env = tmp_path / ".env"
    env.write_text("KEEP=1\n")
    monkeypatch.setattr(setup_neon, "ENV_FILE", env)
    values = {setup_neon.PLATFORM_ADMIN: ADMIN, setup_neon.SAMPLE_ADMIN: ADMIN}
    setup_neon.add_addresses(values)
    first = env.read_text()
    assert first.startswith("KEEP=1\n")
    assert "admin-secret" not in first
    passwords = {setup_neon.password_of(values[name]) for name in setup_neon.ADDRESSES}
    assert len(passwords) == 4
    setup_neon.add_addresses(values)
    assert env.read_text() == first
    printed = capsys.readouterr().out
    assert not any(password in printed for password in passwords)
