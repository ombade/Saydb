import os
from pathlib import Path

import pytest
from dbsay.evals.local import load_settings

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch):
    # All of them: a machine with other databases can have any port set.
    for name in [name for name in os.environ if name.startswith("DBSAY_")]:
        monkeypatch.delenv(name)


def write_env(folder: Path, *lines: str) -> Path:
    path = folder / ".env"
    path.write_text("\n".join(lines))
    return path


def test_reads_env_file_and_hides_passwords(tmp_path: Path):
    path = write_env(
        tmp_path,
        "DBSAY_READ_PASSWORD=hunter-read",
        "DBSAY_WRITE_PASSWORD=hunter-write",
        "DBSAY_ADMIN_PASSWORD=hunter-admin",
        "DBSAY_PAGILA_PORT=6000",
    )
    settings = load_settings(path)
    assert settings.passwords["read"] == "hunter-read"
    assert settings.ports == {"pagila": 6000, "scale": 55433, "sakila": 53306, "mongo": 57017}
    assert "hunter" not in repr(settings)


def test_missing_password_names_the_variable(tmp_path: Path):
    path = write_env(tmp_path, "DBSAY_READ_PASSWORD=x", "DBSAY_WRITE_PASSWORD=")
    with pytest.raises(RuntimeError, match="DBSAY_WRITE_PASSWORD"):
        load_settings(path)
