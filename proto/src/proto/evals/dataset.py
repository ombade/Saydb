"""Load evals/datasets/<name>/questions.jsonl and evals/datasets/writes/cases.jsonl."""

from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ValidationError

from proto.config import REPO_ROOT
from proto.evals.models import Dataset, DatasetHeader, Question, WriteCase, WriteDataset

DATASETS = REPO_ROOT / "evals" / "datasets"


def load_dataset(name: str, root: Path = DATASETS) -> Dataset:
    """Return the header and questions. Raises ValueError naming the line that is wrong."""
    path = root / name / "questions.jsonl"
    if not path.is_file():
        raise ValueError(f"no dataset {name!r}: {path} does not exist")
    header, questions = _load(path, Question)
    return Dataset(header=header, questions=tuple(questions))


def load_write_cases(name: str = "writes", root: Path = DATASETS) -> WriteDataset:
    """Return the header and write requests. Raises ValueError naming the line that is wrong."""
    path = root / name / "cases.jsonl"
    if not path.is_file():
        raise ValueError(f"no write cases {name!r}: {path} does not exist")
    header, cases = _load(path, WriteCase)
    return WriteDataset(header=header, cases=tuple(cases))


def _load[Item: (Question, WriteCase)](
    path: Path, model: type[Item]
) -> tuple[DatasetHeader, Sequence[Item]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines:
        raise ValueError(f"{path} is empty")
    header = _parse(DatasetHeader, lines[0], f"{path}, line 1")
    items = [
        _parse(model, line, f"{path}, line {number}")
        for number, line in enumerate(lines[1:], start=2)
    ]
    seen: set[str] = set()
    for item in items:
        if item.id in seen:
            raise ValueError(f"{path}: the id {item.id} is used twice")
        seen.add(item.id)
        if item.db != header.db:
            raise ValueError(f"{path}: {item.id} is for {item.db}, not {header.db}")
    return header, items


def _parse[Model: BaseModel](model: type[Model], line: str, where: str) -> Model:
    try:
        return model.model_validate_json(line)
    except ValidationError as error:
        raise ValueError(f"{where}: {error}") from error
