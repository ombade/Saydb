"""Find the system to evaluate by name."""

import importlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from dbsay.evals.models import Answer, Ask, Clarification, Dataset, SystemInfo, SystemUnderTest


@dataclass(frozen=True)
class SystemOptions:
    """Command line options a system may need. `dataset` holds the gold SQL: only gold reads it."""

    dataset: Dataset
    model: str | None = None
    cache: bool = False


@dataclass(frozen=True)
class LoadedSystem:
    ask: SystemUnderTest
    info: SystemInfo


SystemFactory = Callable[[SystemOptions], LoadedSystem]


def gold_system(options: SystemOptions) -> LoadedSystem:
    """Answer with the gold SQL. A score under 100% means the harness or a gold query is broken."""
    questions = {question.id: question for question in options.dataset.questions}

    def ask(request: Ask) -> Answer | Clarification:
        sql = questions[request.id].gold_sql
        if sql is None:
            return Clarification(clarifying_question="(the dataset expects a question here)")
        return Answer(sql=sql)

    return LoadedSystem(ask=ask, info=SystemInfo(name="gold"))


SYSTEMS: Mapping[str, SystemFactory] = {"gold": gold_system}


def load_system(name: str, options: SystemOptions) -> LoadedSystem:
    """Return a built-in system, or call the factory at "package.module:function".

    Raises ValueError if there is no such system.
    """
    if name in SYSTEMS:
        return SYSTEMS[name](options)
    module_name, separator, attribute = name.partition(":")
    if not separator:
        raise ValueError(f"no system {name!r}; use {', '.join(SYSTEMS)} or package.module:function")
    try:
        factory: SystemFactory = getattr(importlib.import_module(module_name), attribute)
    except (ImportError, AttributeError) as error:
        raise ValueError(f"cannot load system {name!r}: {error}") from error
    return factory(options)
