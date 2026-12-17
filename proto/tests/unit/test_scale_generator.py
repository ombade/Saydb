"""The scale schema has to be reproducible, or retrieval numbers can't be compared between runs."""

import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).parents[3] / "infra" / "sample-data" / "scale" / "generate.py"

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def generator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("scale_generate", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["scale_generate"] = module  # dataclasses look the module up by name
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def output(generator: ModuleType, tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("scale")
    generator.generate(out)
    return out


@pytest.fixture(scope="module")
def truth(output: Path) -> dict[str, Any]:
    result: dict[str, Any] = json.loads((output / "ground_truth.json").read_text())
    return result


def test_two_runs_are_identical(generator: ModuleType, output: Path, tmp_path: Path):
    generator.generate(tmp_path)
    for name in ("schema.sql", "data.sql", "ground_truth.json"):
        assert (tmp_path / name).read_bytes() == (output / name).read_bytes()


def test_has_at_least_800_tables_with_unique_columns(output: Path):
    tables = re.findall(
        r"create table (\S+) \(\n(.*?)\n\);", (output / "schema.sql").read_text(), re.S
    )
    assert len(tables) >= 800
    for name, body in tables:
        columns = [line.split()[0] for line in body.splitlines()]
        assert len(columns) == len(set(columns)), name


def test_ten_wide_tables(output: Path):
    tables = re.findall(
        r"create table (\S+) \(\n(.*?)\n\);", (output / "schema.sql").read_text(), re.S
    )
    widths = [len(body.splitlines()) for _, body in tables if len(body.splitlines()) >= 60]
    assert len(widths) == 10
    assert max(widths) == 300


def test_thirty_percent_of_relationships_are_undeclared(output: Path, truth: dict[str, Any]):
    relationships = truth["relationships"]
    declared = [r for r in relationships if r["declared"]]
    assert 1 - len(declared) / len(relationships) == pytest.approx(0.30, abs=0.005)
    assert (output / "schema.sql").read_text().count("add foreign key") == len(declared)


def test_users_is_a_hub(truth: dict[str, Any]):
    to_users = [r for r in truth["relationships"] if r["target"] == "core.users"]
    assert len(to_users) > 100
