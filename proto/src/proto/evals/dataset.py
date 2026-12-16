"""Load evals/datasets/<name>/questions.jsonl."""

from pathlib import Path

from pydantic import BaseModel, ValidationError

from proto.config import REPO_ROOT
from proto.evals.models import Dataset, DatasetHeader, Question

DATASETS = REPO_ROOT / "evals" / "datasets"


def load_dataset(name: str, root: Path = DATASETS) -> Dataset:
    """Return the header and questions. Raises ValueError naming the line that is wrong."""
    path = root / name / "questions.jsonl"
    if not path.is_file():
        raise ValueError(f"no dataset {name!r}: {path} does not exist")
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines:
        raise ValueError(f"{path} is empty")
    header = _parse(DatasetHeader, lines[0], f"{path}, line 1")
    questions = [
        _parse(Question, line, f"{path}, line {number}")
        for number, line in enumerate(lines[1:], start=2)
    ]
    seen: set[str] = set()
    for question in questions:
        if question.id in seen:
            raise ValueError(f"{path}: the id {question.id} is used twice")
        seen.add(question.id)
        if question.db != header.db:
            raise ValueError(f"{path}: {question.id} is for {question.db}, not {header.db}")
    return Dataset(header=header, questions=tuple(questions))


def _parse[Model: BaseModel](model: type[Model], line: str, where: str) -> Model:
    try:
        return model.model_validate_json(line)
    except ValidationError as error:
        raise ValueError(f"{where}: {error}") from error
