"""The workflow definition document (format version 1).

One JSON document per saved version. People in the editor, the assistant and the git export all produce this same
shape, and `validation.validate_workflow` is the only place that decides whether one is acceptable.

Step inputs are literals or references:
  "$input.<name>[.<path>]"                 a value the run was started with
  "$steps.<step id>.output[.<path>]"       the output of an earlier step
  "$item[.<path>]"                         inside a for_each: the item being processed
A literal string that starts with "$" is written with "$$" ("$$5" means the text "$5"). References are recognised
only as whole top-level input values, never inside lists or objects.

Control flow (format version 1 since slice 3):
  for_each   runs its sub-steps once per item of a list, one item at a time. A failed item doesn't stop the run: the
             item is recorded as failed, the rest carry on, and the run ends `partially_succeeded`. Its output is
             {"items": [{"index", "item", "status", "error", "outputs": {sub-step id: output}}], "succeeded", "failed"}.
  agent      (slice 6) runs a skill that lists `allowed_tools`: the model may call those tools over several turns, up
             to the skill's `limits.max_turns` and `limits.max_step_tokens`, then answers in the skill's output
             schema. It is wired and conditioned like a skill step and can sit inside a for_each.
  when       on a tool, skill or agent step: run it only when a referenced value is (or is not) one of some literals,
             otherwise record it `skipped` with no output. A step that may be skipped has an output that may be null.
Step ids are unique across the whole workflow, sub-steps included. A sub-step can reference earlier steps outside
its for_each and earlier sub-steps of the same item; steps after the for_each reach sub-step outputs only through
the for_each's output.
"""

import re
from typing import Annotated, Any, Literal

from pydantic import (AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, WithJsonSchema, field_serializer,
                      field_validator, model_validator)

FORMAT_VERSION = 1

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")]
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,62}$")]


def fits_nvarchar(limit: int):
    """A validator for text stored in NVARCHAR(limit). SQL Server counts its length in UTF-16 units, so one emoji counts
    twice: check the stored limit here, or text that passes validation would fail on insert."""
    def check(value: str) -> str:
        if len(value.encode("utf-16-le")) // 2 > limit:
            raise ValueError(f"must be at most {limit} characters (characters outside the Basic Multilingual Plane "
                             "count twice)")
        return value
    return AfterValidator(check)


Name = Annotated[str, StringConstraints(min_length=1, max_length=200), fits_nvarchar(200)]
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
    """Runs only when someone starts one."""

    type: Literal["manual"] = "manual"


class NewArticleTrigger(_Strict):
    """A run per new article that passes the host's priority gate, with the article id in `input`. The host decides
    what a new article is and calls the engine's `fire_trigger` (here: fetch, for articles at or above a scoring
    profile's threshold). Triggered runs are capped per workflow per day by the host."""

    type: Literal["new_article"]
    input: Identifier = Field(description="The integer workflow input that receives the article id.")


DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")  # in week order; Python's date.weekday() indexes it
Day = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
TIME_PATTERN = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
Time = Annotated[str, StringConstraints(pattern=TIME_PATTERN)]
TIMES_SCHEMA = {
    "anyOf": [{"type": "string", "pattern": TIME_PATTERN},
              {"type": "array", "items": {"type": "string", "pattern": TIME_PATTERN}, "minItems": 1, "maxItems": 24,
               "uniqueItems": True}],
    "description": "When to run, in UTC: \"HH:MM\", or a list of up to 24 times a day (\"every 6 hours\" is "
                   "[\"00:00\", \"06:00\", \"12:00\", \"18:00\"]). Stored sorted; one time is stored as a string. No "
                   "more times than the platform's triggered runs a workflow may queue a day (10 by default).",
}


class ScheduleTrigger(_Strict):
    """A run at or after each of the `daily_at` times (UTC), on the `days` listed (every day when omitted), with the
    fixed `input`. When the runner was down, the latest time that has passed today runs when it comes back; earlier
    times that day and missed days are not made up."""

    type: Literal["schedule"]
    daily_at: Annotated[list[Time], WithJsonSchema(TIMES_SCHEMA)] = Field(min_length=1, max_length=24)
    days: list[Day] | None = Field(
        default=None, min_length=1, max_length=7, json_schema_extra={"uniqueItems": True},
        description="The days to run on (UTC), e.g. [\"mon\", \"tue\", \"wed\", \"thu\", \"fri\"] for weekdays. "
                    "Omit it to run every day.")
    input: dict[str, Any] = Field(default_factory=dict, description="The run input, checked like a run's.")

    @field_validator("daily_at", mode="before")
    @classmethod
    def _one_time(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            raise ValueError("give a time as HH:MM (UTC), e.g. 09:00, or a list of them")
        for time in value:
            if isinstance(time, str) and not re.fullmatch(TIME_PATTERN, time):
                raise ValueError(f"{time!r} isn't a time as HH:MM (UTC), e.g. 09:00")
        return value

    @field_validator("daily_at")
    @classmethod
    def _times(cls, value: list[str]) -> list[str]:
        for time in value:
            if value.count(time) > 1:
                raise ValueError(f"{time} is listed twice")
        return sorted(value)

    @field_serializer("daily_at")
    def _stored(self, value: list[str]) -> str | list[str]:
        return value[0] if len(value) == 1 else value  # one time is stored as it always was

    @field_validator("days")
    @classmethod
    def _days(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        for day in value:
            if value.count(day) > 1:
                raise ValueError(f"{day} is listed twice")
        return None if len(value) == len(DAYS) else sorted(value, key=DAYS.index)  # all seven: every day


    def runs_on(self, weekday: int) -> bool:
        """Whether it runs on this day of the week (Monday is 0)."""
        return self.days is None or DAYS[weekday] in self.days


Trigger = Annotated[ManualTrigger | NewArticleTrigger | ScheduleTrigger, Field(discriminator="type")]


class Limits(_Strict):
    # Model tokens the whole run may spend; checked before each step. The host sets the maximum a definition may ask
    # for. At least 1, since a run stops once it has used its whole budget.
    token_budget: int = Field(default=100_000, ge=1)


Scalar = str | int | float | bool | None


class Condition(_Strict):
    """Run the step only when `value` (a reference) is one of `in`, or is none of `not_in`. Exactly one of the two."""

    value: str = Field(description="A reference, e.g. \"$steps.judge.output.verdict\".")
    in_: list[Scalar] | None = Field(default=None, alias="in", min_length=1, max_length=50)
    not_in: list[Scalar] | None = Field(default=None, min_length=1, max_length=50)

    model_config = ConfigDict(extra="forbid", populate_by_name=True, serialize_by_alias=True)

    @model_validator(mode="after")
    def _one_operator(self) -> "Condition":
        if (self.in_ is None) == (self.not_in is None):
            raise ValueError("give exactly one of 'in' and 'not_in'")
        return self

    def holds(self, value: Any) -> bool:
        if self.in_ is not None:
            return any(_same(value, option) for option in self.in_)
        return not any(_same(value, option) for option in self.not_in)


def _same(a: Any, b: Any) -> bool:
    # JSON equality: true is not 1.
    return type(a) is type(b) and a == b if isinstance(a, bool) or isinstance(b, bool) else a == b


class ToolStep(_Strict):
    """Runs one registered tool. Tools are code in the repository; definitions only choose and wire them."""

    id: Identifier
    type: Literal["tool"]
    tool: Identifier
    input: dict[str, Any] = Field(default_factory=dict)
    when: Condition | None = None


class SkillStep(_Strict):
    """Runs a saved skill: one model call with the skill's instructions. The run pins the skill's latest version
    when it is queued, so editing a skill never changes a run already waiting."""

    id: Identifier
    type: Literal["skill"]
    skill: Slug
    input: dict[str, Any] = Field(default_factory=dict)
    when: Condition | None = None


class AgentStep(_Strict):
    """Runs a saved skill that calls tools (its `allowed_tools`): a loop of model turns, each either calling one of
    those tools or answering. The answer is validated against the skill's output schema like a skill step's."""

    id: Identifier
    type: Literal["agent"]
    skill: Slug
    input: dict[str, Any] = Field(default_factory=dict)
    when: Condition | None = None


SubStep = Annotated[ToolStep | SkillStep | AgentStep, Field(discriminator="type")]


class ForEachStep(_Strict):
    """Runs `steps` once per item of the list `items` refers to, one item at a time. No nesting in format version 1."""

    id: Identifier
    type: Literal["for_each"]
    items: str = Field(description="A reference to a list, e.g. \"$steps.extract.output.behaviours\".")
    max_items: int = Field(default=50, ge=1, description="The step fails when the list is longer than this.")
    steps: list[SubStep] = Field(min_length=1)


Step = Annotated[ToolStep | SkillStep | AgentStep | ForEachStep, Field(discriminator="type")]


class SkillLimits(_Strict):
    # Ceiling on the model's reply. The run's remaining token budget lowers it further when that is smaller.
    max_output_tokens: int = Field(default=8000, ge=1, le=64000)
    # Skills that call tools only (agent steps): the most model calls, and the most tokens (input and output of every
    # turn together) one step may spend. Optional, so the stored form of every other skill is unchanged.
    max_turns: int | None = Field(default=None, ge=2)
    max_step_tokens: int | None = Field(default=None, ge=1)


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
    # Tools the model may call. A skill with tools runs only in an agent step; one without, only in a skill step.
    allowed_tools: list[Identifier] = Field(default_factory=list, max_length=16)
    limits: SkillLimits = Field(default_factory=SkillLimits)

    def document(self) -> dict[str, Any]:
        return self.model_dump(mode="json", by_alias=True, exclude_none=True)


class WorkflowDefinition(_Strict):
    format_version: Literal[1] = FORMAT_VERSION
    kind: Literal["workflow"] = "workflow"
    slug: Slug
    name: Name
    description: str = Field(default="", max_length=4000)
    # Only the latest version's trigger is live: saving a version with a manual trigger turns triggering off.
    trigger: Trigger = Field(default_factory=ManualTrigger)

    @field_validator("trigger", mode="before")
    @classmethod
    def _manual_by_default(cls, value: Any) -> Any:
        # Before slice 9 the trigger had only one type, so `{}` meant manual; keep accepting it.
        return {**value, "type": "manual"} if isinstance(value, dict) and "type" not in value else value
    inputs: list[WorkflowInput] = Field(default_factory=list)
    limits: Limits = Field(default_factory=Limits)
    steps: list[Step] = Field(min_length=1)

    def document(self) -> dict[str, Any]:
        """The canonical stored form: every default filled in, so equal workflows store equal documents. Unset optional
        fields (`when`, a condition's unused operator) are left out, so documents saved before they existed are
        unchanged."""
        return self.model_dump(mode="json", by_alias=True, exclude_none=True)

    def all_steps(self) -> list[ToolStep | SkillStep | AgentStep | ForEachStep]:
        """Every step in document order, each for_each followed by its sub-steps."""
        flat: list[ToolStep | SkillStep | AgentStep | ForEachStep] = []
        for step in self.steps:
            flat.append(step)
            if step.type == "for_each":
                flat.extend(step.steps)
        return flat

    def skills(self) -> list[str]:
        return list(dict.fromkeys(step.skill for step in self.all_steps() if step.type in ("skill", "agent")))
