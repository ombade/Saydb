"""Versioned prompt files (LLD 13.1).

`prompts/baseline.v1.md` starts with its details in TOML between two `+++` lines. The rest is a
Jinja2 template. A prompt that has been used in an eval is never edited; it gets a new version.
"""

import re
import tomllib
from pathlib import Path
from typing import Literal

from jinja2 import Environment, StrictUndefined
from pydantic import BaseModel, ConfigDict

from proto.config import REPO_ROOT
from proto.llm.models import Message

PROMPT_DIRECTORY = REPO_ROOT / "prompts"
FRONT_MATTER = re.compile(r"\+\+\+\n(.*?)\n\+\+\+\n(.*)", re.DOTALL)


class Prompt(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    version: int
    inputs: tuple[str, ...]
    model_hint: Literal["main", "small"] = "main"
    template: str

    @property
    def label(self) -> str:
        return f"{self.name}.v{self.version}"

    def render(self, **inputs: object) -> str:
        """Fill in the template. Raises ValueError unless exactly the declared inputs are given."""
        if set(inputs) != set(self.inputs):
            raise ValueError(f"{self.label} needs {sorted(self.inputs)}, but got {sorted(inputs)}")
        # The text goes to a model, not to a browser, so there is nothing to escape.
        environment = Environment(undefined=StrictUndefined, trim_blocks=True, autoescape=False)  # noqa: S701
        return environment.from_string(self.template).render(inputs).strip()

    def message(self, role: Literal["system", "user"], **inputs: object) -> Message:
        return Message(role=role, content=self.render(**inputs), prompt=self.label)


def load_prompt(name: str, version: int, directory: Path = PROMPT_DIRECTORY) -> Prompt:
    """Read one prompt file. Raises ValueError if its details don't match its file name."""
    path = directory / f"{name}.v{version}.md"
    match = FRONT_MATTER.fullmatch(path.read_text())
    if match is None:
        raise ValueError(f"{path.name} doesn't start with +++ details +++")
    prompt = Prompt(**tomllib.loads(match[1]), template=match[2])
    if (prompt.name, prompt.version) != (name, version):
        raise ValueError(f"{path.name} says it is {prompt.label}")
    return prompt
