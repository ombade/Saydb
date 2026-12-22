import tomllib
from pathlib import Path

import dbsay

PYPROJECT = Path(__file__).parents[2] / "pyproject.toml"


def test_the_package_and_its_metadata_have_one_version():
    metadata = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]
    assert dbsay.__version__ == metadata["version"]
