"""Tools: Python functions the host registers, each with a pydantic input and output model.

Definitions can only choose registered tools and wire their inputs; no code is ever supplied by a definition. The
models double as the tools' published schemas (for validation now, for the editor and the assistant later).
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel


class ToolError(Exception):
    """Raised by a tool for a failure the person running the workflow should read (e.g. "Article 7 not found").

    Any other exception is reported as an internal error without its message, since that may hold internals.
    """


@dataclass
class ToolContext:
    run_id: int
    step_id: str
    tokens_used: int = 0
    model: str | None = None  # set by a step that called a model, recorded with the step

    def record_tokens(self, tokens: int) -> None:
        """Count model tokens the tool spent against the run's budget."""
        if tokens < 0:
            raise ValueError("tokens must not be negative")
        self.tokens_used += tokens


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    run: Callable[[Any, ToolContext], BaseModel]
    # May an agent step's model call it? Opt-in: only tools that read (or check) and are safe to run with whatever
    # input a model chooses. Never one that writes somewhere people rely on.
    for_agents: bool = False

    def input_schema(self) -> dict[str, Any]:
        return self.input_model.model_json_schema()

    def output_schema(self) -> dict[str, Any]:
        return self.output_model.model_json_schema()


@dataclass
class ToolRegistry:
    _tools: dict[str, Tool] = field(default_factory=dict)

    def register(self, tool: Tool) -> Tool:
        if tool.name in self._tools:
            raise ValueError(f"tool '{tool.name}' is already registered")
        self._tools[tool.name] = tool
        return tool

    def tool(self, *, name: str, description: str, input_model: type[BaseModel], output_model: type[BaseModel],
             for_agents: bool = False):
        """Decorator form of `register`."""

        def decorate(run: Callable[[Any, ToolContext], BaseModel]) -> Callable[[Any, ToolContext], BaseModel]:
            self.register(Tool(name, description, input_model, output_model, run, for_agents))
            return run

        return decorate

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def __iter__(self) -> Iterable[Tool]:
        return iter(sorted(self._tools.values(), key=lambda tool: tool.name))
