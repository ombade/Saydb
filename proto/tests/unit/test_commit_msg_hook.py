"""The commit-msg hook keeps attribution lines and emojis out of history."""

import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).parents[3] / "scripts" / "hooks" / "commit-msg"

pytestmark = pytest.mark.unit


def run_hook(tmp_path: Path, message: str) -> subprocess.CompletedProcess[str]:
    message_file = tmp_path / "COMMIT_EDITMSG"
    message_file.write_text(message, encoding="utf-8")
    return subprocess.run(  # noqa: S603 - fixed command, test input is only file content
        [sys.executable, str(HOOK), str(message_file)], capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize(
    "line",
    [
        "Co-Authored-By: x",
        "co-authored-by: x",
        "Claude-Session: 123",
        "Generated with a tool",
        "Made in Claude Code",
        "see anthropic.com",
        "AI-generated",
        "ship it \U0001f680",
        "done ✅",
    ],
)
def test_rejects_attribution_and_emoji(tmp_path: Path, line: str):
    result = run_hook(tmp_path, f"P0-02: add hooks\n\n{line}\n")
    assert result.returncode == 1
    assert "commit message rejected" in result.stderr


@pytest.mark.parametrize(
    "message",
    [
        "P0-02: add hooks\n",
        "P0-02: follow the rules in CLAUDE.md\n",
        "P1-13: prefer orders -> customer paths\n",
        "P0-02: add hooks\n\n# Co-Authored-By in a comment line, which git drops\n",
    ],
)
def test_accepts_normal_messages(tmp_path: Path, message: str):
    result = run_hook(tmp_path, message)
    assert result.returncode == 0, result.stderr
