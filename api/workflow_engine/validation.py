"""Whether a workflow document is acceptable, and whether a run's input fits its workflow.

Every problem becomes one "field.path: message" string, the shape the host's API returns for a 422, so an editor can
put each message next to the field that caused it. Validation happens on save; a run never starts from a document
that fails it.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, StrictStr, ValidationError, create_model

from workflow_engine import references
from workflow_engine.definitions import SkillDefinition, WorkflowDefinition, WorkflowInput
from workflow_engine.registry import ToolRegistry
from workflow_engine.schemas import check_schema, model_from_schema


@dataclass(frozen=True)
class Caps:
    """Platform maximums a definition may not exceed (the host sets them from its settings)."""

    max_token_budget: int = 1_000_000
    max_steps: int = 50


class Invalid(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


_STEP_TYPES = {"tool", "skill"}


def pydantic_errors(error: ValidationError, prefix: tuple[str, ...] = ()) -> list[str]:
    messages = []
    for issue in error.errors():
        loc = list(issue["loc"])
        # The step union puts its tag in the path (steps.0.tool.id); drop it so paths match the document.
        loc = [part for i, part in enumerate(loc)
               if not (i >= 2 and loc[i - 2] == "steps" and isinstance(loc[i - 1], int) and part in _STEP_TYPES)]
        field = ".".join(str(part) for part in (*prefix, *loc))
        message = issue["msg"].removeprefix("Value error, ")
        messages.append(f"{field}: {message}" if field else message)
    return messages


SkillLookup = Callable[[str], SkillDefinition | None]


def _no_skills(slug: str) -> None:
    return None


def validate_workflow(
    document: Any, registry: ToolRegistry, caps: Caps = Caps(), skills: SkillLookup = _no_skills
) -> WorkflowDefinition:
    """The parsed definition, or Invalid listing every problem found. `skills` returns a saved skill's latest version."""
    try:
        definition = WorkflowDefinition.model_validate(document)
    except ValidationError as error:
        raise Invalid(pydantic_errors(error)) from None
    errors = _check(definition, registry, caps, skills)
    if errors:
        raise Invalid(errors)
    return definition


def validate_skill(document: Any, caps: Caps = Caps()) -> SkillDefinition:
    try:
        skill = SkillDefinition.model_validate(document)
    except ValidationError as error:
        raise Invalid(pydantic_errors(error)) from None
    errors = check_schema(skill.input_schema, "input_schema") + check_schema(skill.output_schema, "output_schema")
    if skill.limits.max_output_tokens > caps.max_token_budget:
        errors.append(f"limits.max_output_tokens: at most {caps.max_token_budget} on this platform")
    if not errors:
        try:  # what the runner will build; a failure here would otherwise surface only when the skill is used
            skill_models(skill)
        except Exception as error:
            errors.append(f"output_schema: could not be turned into a model ({type(error).__name__})")
    if errors:
        raise Invalid(errors)
    return skill


def skill_models(skill: SkillDefinition) -> tuple[type[BaseModel], type[BaseModel]]:
    """Pydantic models for a validated skill's input and output."""
    name = "".join(part.title() for part in skill.slug.split("-"))
    return model_from_schema(skill.input_schema, f"{name}Input"), model_from_schema(skill.output_schema, f"{name}Output")


_INPUT_TYPES: dict[str, Any] = {
    "string": StrictStr, "integer": StrictInt, "number": StrictInt | StrictFloat, "boolean": StrictBool,
    "array": list[Any], "object": dict[str, Any],
}


def validate_run_input(definition: WorkflowDefinition, data: Any) -> dict[str, Any]:
    """The run input as stored (only the values given), or Invalid with "input.<name>: message" errors."""
    fields: dict[str, Any] = {}
    for index, item in enumerate(definition.inputs):
        kind = _INPUT_TYPES[item.type]
        # Field names are positional with the input name as alias, so names like "copy" can't shadow BaseModel.
        fields[f"f{index}"] = (kind, Field(alias=item.name)) if item.required else (kind | None, Field(None, alias=item.name))
    model = create_model("RunInput", __config__=ConfigDict(extra="forbid"), **fields)
    try:
        parsed = model.model_validate({} if data is None else data)
    except ValidationError as error:
        raise Invalid(pydantic_errors(error, prefix=("input",))) from None
    return parsed.model_dump(mode="json", by_alias=True, exclude_unset=True)


def _check(definition: WorkflowDefinition, registry: ToolRegistry, caps: Caps, skills: SkillLookup) -> list[str]:
    errors = []
    if definition.limits.token_budget > caps.max_token_budget:
        errors.append(f"limits.token_budget: at most {caps.max_token_budget} on this platform")
    if len(definition.steps) > caps.max_steps:
        errors.append(f"steps: at most {caps.max_steps} steps on this platform")
    inputs: dict[str, WorkflowInput] = {}
    for index, item in enumerate(definition.inputs):
        if item.name in inputs:
            errors.append(f"inputs.{index}.name: '{item.name}' is used by another input")
        inputs.setdefault(item.name, item)
    earlier: dict[str, dict[str, Any] | None] = {}  # step id -> its output schema (None when the step is unknown)
    for index, step in enumerate(definition.steps):
        where = f"steps.{index}"
        if step.id in earlier:
            errors.append(f"{where}.id: '{step.id}' is used by an earlier step")
        output_schema = None
        if step.type == "tool":
            tool = registry.get(step.tool)
            if tool is None:
                errors.append(f"{where}.tool: unknown tool '{step.tool}'")
            else:
                errors += _check_step_input(where, step.input, f"tool '{tool.name}'", tool.input_schema(), inputs, earlier)
                output_schema = tool.output_schema()
        else:
            skill = skills(step.skill)
            if skill is None:
                errors.append(f"{where}.skill: no saved skill '{step.skill}'")
            else:
                input_model, output_model = skill_models(skill)
                errors += _check_step_input(where, step.input, f"skill '{skill.slug}'", input_model.model_json_schema(),
                                            inputs, earlier)
                output_schema = output_model.model_json_schema()
        earlier.setdefault(step.id, output_schema)
    return errors


def _check_step_input(
    where: str, given: dict[str, Any], target: str, schema: dict[str, Any], inputs: dict[str, WorkflowInput],
    earlier: dict[str, dict[str, Any] | None],
) -> list[str]:
    errors = []
    properties = schema.get("properties", {})
    for name in sorted(set(schema.get("required", [])) - given.keys()):
        errors.append(f"{where}.input.{name}: required by {target}")
    for name, value in given.items():
        field = f"{where}.input.{name}"
        if name not in properties:
            errors.append(f"{field}: {target} has no input '{name}'")
            continue
        try:
            source, problem = _source_types(value, inputs, earlier)
        except references.InvalidReference as error:
            errors.append(f"{field}: {error}")
            continue
        if problem:
            errors.append(f"{field}: {problem}")
            continue
        target = _types(properties[name], schema)
        if source is not None and target is not None and not _fits(source, target):
            errors.append(f"{field}: expected {_describe(target)}, got {_describe(source)}")
    return errors


def _source_types(
    value: Any, inputs: dict[str, WorkflowInput], earlier: dict[str, dict[str, Any] | None]
) -> tuple[set[str] | None, str | None]:
    """The JSON types `value` can produce (None when unknown), or a problem with the reference."""
    reference = references.parse(value)
    if reference is None:
        return {_json_type(references.literal(value))}, None
    if reference.root == "input":
        name, *rest = reference.path
        item = inputs.get(name)
        if item is None:
            return None, f"no workflow input '{name}'"
        if rest and item.type not in ("array", "object"):
            return None, f"input '{name}' is {item.type} and has no fields"
        if rest:
            return None, None  # inside a free-form array or object: unknown until the run
        return {item.type} | (set() if item.required else {"null"}), None
    if reference.step_id not in earlier:
        return None, f"'{reference.step_id}' is not an earlier step"
    schema = earlier[reference.step_id]
    if schema is None:
        return None, None  # its unknown tool or skill is already reported
    node, problem = _walk(schema, reference.path)
    if problem:
        return None, f"{problem} in the output of step '{reference.step_id}'"
    return _types(node, schema), None


def _deref(node: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in node:
        node = root.get("$defs", {}).get(node["$ref"].rsplit("/", 1)[-1], {})
    return node


def _without_null(node: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    """The one non-null member of an Optional[...] schema, else the node itself."""
    members = [_deref(m, root) for m in node.get("anyOf", []) if m.get("type") != "null"]
    return members[0] if len(members) == 1 else node


def _walk(schema: dict[str, Any], path: tuple[str, ...]) -> tuple[dict[str, Any], str | None]:
    node = schema
    for segment in path:
        node = _without_null(_deref(node, schema), schema)
        if "anyOf" in node or "oneOf" in node:
            return {}, None  # one of several shapes: which fields exist is only known at run time
        if "properties" in node:
            if segment not in node["properties"]:
                return {}, f"no field '{segment}'"
            node = node["properties"][segment]
        elif node.get("type") == "array":
            if not segment.isdigit():
                return {}, f"'{segment}' is not a list index"
            node = node.get("items", {})
        elif _types(node, schema) is None or node.get("additionalProperties"):
            return {}, None  # free-form: unknown until the run
        else:
            return {}, f"no field '{segment}'"
    return node, None


def _types(node: dict[str, Any], root: dict[str, Any]) -> set[str] | None:
    node = _deref(node, root)
    if "type" in node:
        return set(node["type"]) if isinstance(node["type"], list) else {node["type"]}
    for key in ("anyOf", "oneOf"):
        if key in node:
            members = [_types(member, root) for member in node[key]]
            return None if any(m is None for m in members) else set().union(*members)
    if "const" in node:
        return {_json_type(node["const"])}
    if "enum" in node:
        return {_json_type(value) for value in node["enum"]}
    return None  # Any


def _fits(source: set[str], target: set[str]) -> bool:
    return all(kind in target or (kind == "integer" and "number" in target) for kind in source)


def _describe(kinds: set[str]) -> str:
    return " or ".join(sorted(kinds))


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    return "array" if isinstance(value, list) else "object"
