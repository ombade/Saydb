"""Print the dbsay version from packages/sdk/pyproject.toml, for the release workflow."""

import tomllib
from pathlib import Path

PYPROJECT = Path(__file__).parents[1] / "packages" / "sdk" / "pyproject.toml"

if __name__ == "__main__":
    print(tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]["version"])
