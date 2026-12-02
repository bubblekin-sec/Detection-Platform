"""What the engine needs from its host, as interfaces. Each host supplies its own implementations.

  ModelClient       one structured-output model call (skill steps)
  CatalogProvider   search over the organisation's detection catalog (catalog tools; catalog.py has an in-memory one)

Tools, identity strings and runner liveness are plain functions and values; see PORTING.md.
"""

from dataclasses import dataclass
from typing import Literal, Protocol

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


class ModelClient(Protocol):
    def complete_json(self, *, tier: Tier, system: str, user: str, schema: type[BaseModel], max_tokens: int) -> ModelResult:
        """One request whose reply is validated against `schema`. Maps `tier` to a real model; raises ModelError."""
        ...


class CatalogProvider(Protocol):
    def by_technique(self, technique_ids: list[str]) -> list[CatalogHit]:
        """Rules tagged with each technique, its parent, or one of its sub-techniques (see catalog.py). Compare
        current ATT&CK ids on both sides (attack.AttackCatalog.check), or renumbered techniques read as gaps."""
        ...

    def search(self, text: str, limit: int) -> list[CatalogHit]:
        """At most `limit` rules whose title or query best match the text, closest first."""
        ...
