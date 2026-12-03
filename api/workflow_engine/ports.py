"""What the engine needs from its host, as interfaces. Each host supplies its own implementations.

  ModelClient       one structured-output model call (skill steps), and one turn of a tool-calling loop (agent steps)
  CatalogProvider   search over the organisation's detection catalog (catalog tools; catalog.py has an in-memory one)

Tools, identity strings and runner liveness are plain functions and values; see PORTING.md.
"""

from dataclasses import dataclass
from typing import Any, Literal, Protocol

from pydantic import BaseModel

from workflow_engine.catalog import CatalogHit

Tier = Literal["fast", "strong"]


class ModelError(Exception):
    """A model call failed. The message is stored with the step and shown to people, so it must not hold secrets.

    When the provider returned a response that was unusable (a refusal, the token limit, the wrong shape), pass the
    tokens it billed so they count against the run's budget."""

    def __init__(self, message: str, *, input_tokens: int = 0, output_tokens: int = 0):
        super().__init__(message)
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


@dataclass(frozen=True)
class ModelResult:
    output: BaseModel  # an instance of the schema that was asked for
    model: str  # the model that served the call, as the provider names it
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class ToolSpec:
    """A tool offered to the model: its name, what it does, and the JSON Schema of its arguments."""

    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str  # the provider's id for the call, echoed back with its result
    name: str
    arguments: dict[str, Any] | None  # None when the model's arguments were not a JSON object


@dataclass(frozen=True)
class ToolOutcome:
    call_id: str
    content: str
    is_error: bool = False


@dataclass(frozen=True)
class AgentTurn:
    """One model reply in a tool-calling loop: either tool calls, or the answer (an instance of the schema asked for).

    `native` is whatever the client needs to send this reply back in the next request (the provider's own message);
    the engine passes it back unchanged and never stores it."""

    calls: tuple[ToolCall, ...]
    answer: BaseModel | None
    model: str
    input_tokens: int
    output_tokens: int
    native: Any = None


# The conversation so far, after the first user message: each reply, then the results of the tools it called.
History = list[AgentTurn | tuple[ToolOutcome, ...]]


class ModelClient(Protocol):
    def complete_json(self, *, tier: Tier, system: str, user: str, schema: type[BaseModel], max_tokens: int) -> ModelResult:
        """One request whose reply is validated against `schema`. Maps `tier` to a real model; raises ModelError."""
        ...

    def call_tools(
        self, *, tier: Tier, system: str, user: str, history: History, tools: list[ToolSpec], schema: type[BaseModel],
        final: bool, max_tokens: int,
    ) -> AgentTurn:
        """One turn of an agent step (optional: a host without it can run every step but agent steps).

        Send `system`, `user`, then `history`, offering `tools` and asking for a structured reply matching `schema`
        when the model answers instead of calling a tool (tool choice "auto"; the model calls at most one tool per
        turn). With `final`, the model may not call tools and must answer (the tools are still sent: providers need
        their definitions to read the calls in `history`; set tool choice to "none"). Return the reply's tool calls, or its
        answer validated into `schema`. Raise ModelError for a failed call, a refusal, the token limit, or an answer
        that doesn't match `schema` (with the tokens billed)."""
        ...


class CatalogProvider(Protocol):
    def by_technique(self, technique_ids: list[str]) -> list[CatalogHit]:
        """Rules tagged with each technique, its parent, or one of its sub-techniques (see catalog.py). Compare
        current ATT&CK ids on both sides (attack.AttackCatalog.check), or renumbered techniques read as gaps."""
        ...

    def search(self, text: str, limit: int) -> list[CatalogHit]:
        """At most `limit` rules whose title or query best match the text, closest first."""
        ...
