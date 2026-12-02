"""The workflow definition document (format version 1).

One JSON document per saved version. People in the editor, the assistant and the git export all produce this same
shape, and `validation.validate_workflow` is the only place that decides whether one is acceptable.

Step inputs are literals or references:
  "$input.<name>[.<path>]"                 a value the run was started with
  "$steps.<step id>.output[.<path>]"       the output of an earlier step
A literal string that starts with "$" is written with "$$" ("$$5" means the text "$5"). References are recognised
only as whole top-level input values, never inside lists or objects.
"""

from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

FORMAT_VERSION = 1

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")]
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,62}$")]


def _fits_nvarchar_200(value: str) -> str:
    # SQL Server counts NVARCHAR length in UTF-16 units, so one emoji counts twice. Check the stored limit here, or a
    # name that passes validation would fail on insert.
    if len(value.encode("utf-16-le")) // 2 > 200:
        raise ValueError("must be at most 200 characters (characters outside the Basic Multilingual Plane count twice)")
    return value


Name = Annotated[str, StringConstraints(min_length=1, max_length=200), AfterValidator(_fits_nvarchar_200)]
InputType = Literal["string", "integer", "number", "boolean", "array", "object"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WorkflowInput(_Strict):
    """A value supplied when the run is started."""

    name: Identifier
    type: InputType
    description: str = Field(default="", max_length=2000)
    required: bool = True


class ManualTrigger(_Strict):
    type: Literal["manual"] = "manual"


class Limits(_Strict):
    # Model tokens the whole run may spend; checked before each step. The host sets the maximum a definition may ask
    # for. At least 1, since a run stops once it has used its whole budget.
    token_budget: int = Field(default=100_000, ge=1)


class ToolStep(_Strict):
    """Runs one registered tool. Tools are code in the repository; definitions only choose and wire them."""

    id: Identifier
    type: Literal["tool"]
    tool: Identifier
    input: dict[str, Any] = Field(default_factory=dict)


class SkillStep(_Strict):
    """Runs a saved skill: one model call with the skill's instructions. The run pins the skill's latest version
    when it is queued, so editing a skill never changes a run already waiting."""

    id: Identifier
    type: Literal["skill"]
    skill: Slug
    input: dict[str, Any] = Field(default_factory=dict)


# for_each and condition steps join this union in slice 3 (docs/plans/workflow-builder.md).
Step = Annotated[ToolStep | SkillStep, Field(discriminator="type")]


class SkillLimits(_Strict):
    # Ceiling on the model's reply. The run's remaining token budget lowers it further when that is smaller.
    max_output_tokens: int = Field(default=8000, ge=1, le=64000)


class SkillDefinition(_Strict):
    """Instructions for one structured model call, with the JSON Schema subset (schemas.py) of its input and output.

    The instructions become the system prompt after the engine's own framing, which tells the model that the input is
    data and that instructions inside it are to be ignored. Editing a skill is therefore a trusted action.
    """

    format_version: Literal[1] = FORMAT_VERSION
    kind: Literal["skill"] = "skill"
    slug: Slug
    name: Name
    description: str = Field(default="", max_length=4000)
    instructions: str = Field(min_length=1, max_length=40_000)
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    model_tier: Literal["fast", "strong"] = "strong"
    # Tools the model may call; agent steps (slice 6) will use it. Must be empty until then.
    allowed_tools: list[Identifier] = Field(default_factory=list, max_length=0)
    limits: SkillLimits = Field(default_factory=SkillLimits)

    def document(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class WorkflowDefinition(_Strict):
    format_version: Literal[1] = FORMAT_VERSION
    kind: Literal["workflow"] = "workflow"
    slug: Slug
    name: Name
    description: str = Field(default="", max_length=4000)
    trigger: ManualTrigger = Field(default_factory=ManualTrigger)
    inputs: list[WorkflowInput] = Field(default_factory=list)
    limits: Limits = Field(default_factory=Limits)
    steps: list[Step] = Field(min_length=1)

    def document(self) -> dict[str, Any]:
        """The canonical stored form: every default filled in, so equal workflows store equal documents."""
        return self.model_dump(mode="json")

    def skills(self) -> list[str]:
        return list(dict.fromkeys(step.skill for step in self.steps if step.type == "skill"))
