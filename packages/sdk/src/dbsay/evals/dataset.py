"""Load the files under evals/datasets."""

from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path

import yaml
from pydantic import BaseModel, ValidationError

from dbsay.evals.local import REPO_ROOT
from dbsay.evals.models import (
    DashboardCase,
    DashboardDataset,
    Dataset,
    DatasetHeader,
    GlossaryEntry,
    Question,
    VerifiedQuery,
    WriteCase,
    WriteDataset,
)

DATASETS = REPO_ROOT / "evals" / "datasets"


def load_dataset(name: str, root: Path = DATASETS) -> Dataset:
    """Return the header and questions. Raises ValueError naming the line that is wrong."""
    path = root / name / "questions.jsonl"
    if not path.is_file():
        raise ValueError(f"no dataset {name!r}: {path} does not exist")
    header, questions = _load(path, Question)
    return Dataset(header=header, questions=tuple(questions))


def load_subset(name: str, subset: str, root: Path = DATASETS) -> Dataset:
    """Return the dataset with only the questions listed in `subsets/<subset>.txt`, in that order.

    The file has one question id per line; `#` starts a comment. Raises ValueError for a missing
    file, an unknown or repeated id, or a file without ids.
    """
    dataset = load_dataset(name, root)
    path = root / name / "subsets" / f"{subset}.txt"
    if not path.is_file():
        raise ValueError(f"no subset {subset!r} for {name}: {path} does not exist")
    ids = [line.split("#", 1)[0].strip() for line in path.read_text(encoding="utf-8").splitlines()]
    ids = [question_id for question_id in ids if question_id]
    if not ids:
        raise ValueError(f"{path} has no question ids")
    repeated = sorted({question_id for question_id in ids if ids.count(question_id) > 1})
    if repeated:
        raise ValueError(f"{path} lists {', '.join(repeated)} twice")
    by_id = {question.id: question for question in dataset.questions}
    unknown = [question_id for question_id in ids if question_id not in by_id]
    if unknown:
        raise ValueError(f"{path} lists ids that are not in {name}: {', '.join(unknown)}")
    return dataset.model_copy(update={"questions": tuple(by_id[i] for i in ids)})


def load_write_cases(name: str = "writes", root: Path = DATASETS) -> WriteDataset:
    """Return the header and write requests. Raises ValueError naming the line that is wrong."""
    path = root / name / "cases.jsonl"
    if not path.is_file():
        raise ValueError(f"no write cases {name!r}: {path} does not exist")
    header, cases = _load(path, WriteCase)
    return WriteDataset(header=header, cases=tuple(cases))


def load_dashboard_cases(name: str = "dashboards", root: Path = DATASETS) -> DashboardDataset:
    """Return the header and dashboard requests. Raises ValueError naming the line that is
    wrong."""
    path = root / name / "cases.jsonl"
    if not path.is_file():
        raise ValueError(f"no dashboard cases {name!r}: {path} does not exist")
    header, cases = _load(path, DashboardCase)
    return DashboardDataset(header=header, cases=tuple(cases))


def load_glossary(name: str, root: Path = DATASETS) -> tuple[GlossaryEntry, ...]:
    """Return the terms, or nothing if the dataset has no glossary.

    Raises ValueError naming the entry that is wrong.
    """
    path = root / name / "glossary.yaml"
    if not path.is_file():
        return ()
    items = yaml.safe_load(path.read_text(encoding="utf-8"))
    entries = [
        _validate(partial(GlossaryEntry.model_validate, item), f"{path}, entry {number}")
        for number, item in enumerate(items, start=1)
    ]
    _check_unique(path, [entry.id for entry in entries])
    return tuple(entries)


def load_verified_queries(name: str, root: Path = DATASETS) -> tuple[VerifiedQuery, ...]:
    """Return the verified queries, or nothing if the dataset has none.

    Raises ValueError naming the line that is wrong.
    """
    path = root / name / "verified_queries.jsonl"
    if not path.is_file():
        return ()
    lines = path.read_text(encoding="utf-8").splitlines()
    queries = [
        _parse(VerifiedQuery, line, f"{path}, line {number}")
        for number, line in enumerate(lines, start=1)
    ]
    _check_unique(path, [query.id for query in queries])
    return tuple(queries)


def _load[Item: (Question, WriteCase, DashboardCase)](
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
    _check_unique(path, [item.id for item in items])
    for item in items:
        if item.db != header.db:
            raise ValueError(f"{path}: {item.id} is for {item.db}, not {header.db}")
    return header, items


def _check_unique(path: Path, ids: Sequence[str]) -> None:
    for position, item_id in enumerate(ids):
        if item_id in ids[:position]:
            raise ValueError(f"{path}: the id {item_id} is used twice")


def _parse[Model: BaseModel](model: type[Model], line: str, where: str) -> Model:
    return _validate(partial(model.model_validate_json, line), where)


def _validate[Model: BaseModel](build: Callable[[], Model], where: str) -> Model:
    try:
        return build()
    except ValidationError as error:
        raise ValueError(f"{where}: {error}") from error
