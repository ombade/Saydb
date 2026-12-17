import tomllib
from importlib.metadata import version
from pathlib import Path

import dbsay
import pytest

pytestmark = pytest.mark.unit


def test_version_is_the_same_everywhere():
    project = tomllib.loads((Path(__file__).parents[2] / "pyproject.toml").read_text())
    assert dbsay.__version__ == version("dbsay") == project["project"]["version"]
