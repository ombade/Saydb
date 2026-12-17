"""What every tool has in common: checked arguments in, short text out (LLD 9.6)."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from dbsay.security.untrusted import neutralise, one_line
from pydantic import BaseModel, ValidationError
from pydantic.json_schema import GenerateJsonSchema

from proto.llm import ToolCall, ToolSpec

MAX_ECHO = 80


class _ShortSchema(GenerateJsonSchema):
    """Leaves out the titles pydantic makes from field names. They cost tokens and say nothing."""

    def field_title_should_be_set(self, schema: object) -> bool:
        return False


def json_schema(arguments: type[BaseModel]) -> dict[str, Any]:
    schema = arguments.model_json_schema(schema_generator=_ShortSchema)
    schema.pop("title", None)
    schema.pop("description", None)  # the docstring is for readers of the code
    return schema


def parse_arguments[Arguments: BaseModel](kind: type[Arguments], text: str) -> Arguments | str:
    """Read the model's arguments. If they don't fit, return what is wrong, for the model."""
    try:
        return kind.model_validate_json(text)
    except ValidationError as error:
        problems = "; ".join(
            ": ".join(filter(None, [".".join(map(str, item["loc"])), item["msg"]]))
            for item in error.errors(include_input=False, include_url=False)[:3]
        )
    except UnicodeEncodeError:
        problems = "the arguments are not valid Unicode text"
    fields = ", ".join(kind.model_json_schema()["properties"])
    return f"bad arguments: {echo(problems, 300)}. Send a JSON object with: {fields}"


def echo(text: str, max_length: int = MAX_ECHO) -> str:
    """Prepare text the model sent, or an error quoting it, for a result outside the wrapper."""
    return neutralise(one_line(text, max_length))


@dataclass(frozen=True)
class Tool[Arguments: BaseModel]:
    """`answer` gets valid arguments and wraps database text as untrusted itself."""

    name: str
    description: str
    arguments: type[Arguments]
    answer: Callable[[Arguments], str]

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.name, description=self.description, parameters=json_schema(self.arguments)
        )

    def run(self, arguments_json: str) -> str:
        """Return the result, or what is wrong with the arguments. Never raises for those."""
        arguments = parse_arguments(self.arguments, arguments_json)
        return arguments if isinstance(arguments, str) else self.answer(arguments)


class Toolbox:
    """The tools of one question. Raises ValueError if two have the same name."""

    def __init__(self, tools: Iterable[Tool[Any]]) -> None:
        listed = list(tools)
        self._tools = {tool.name: tool for tool in listed}
        if len(self._tools) != len(listed):
            raise ValueError("two tools have the same name")

    @property
    def specs(self) -> list[ToolSpec]:
        return [tool.spec for tool in self._tools.values()]

    def run(self, call: ToolCall) -> str:
        """Run one call. An unknown tool is an answer to the model, not an exception."""
        tool = self._tools.get(call.name)
        if tool is None:
            return f"there is no tool {echo(call.name)!r}. Tools: {', '.join(self._tools)}"
        return tool.run(call.arguments)
