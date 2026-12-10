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
from workflow_engine.definitions import (
    AgentStep,
    ForEachStep,
    SkillDefinition,
    SkillStep,
    ToolStep,
    WorkflowDefinition,
    WorkflowInput,
)
from workflow_engine.registry import ToolRegistry
from workflow_engine.schemas import check_schema, model_from_schema


@dataclass(frozen=True)
class Caps:
    """Platform maximums a definition may not exceed (the host sets them from its settings)."""

    max_token_budget: int = 1_000_000
    max_steps: int = 50  # counting the steps inside each for_each
    max_items: int = 100  # the largest for_each `max_items` a definition may ask for
    max_turns: int = 10  # the largest `limits.max_turns` a skill that calls tools may ask for
    # The triggered runs a workflow may queue a day (the host's cap on fire_trigger), so a schedule can't ask for more
    # times a day than will run; None (or 0, triggers off) doesn't check.
    max_triggered_runs_per_day: int | None = None


class Invalid(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


_STEP_TYPES = {"tool", "skill", "agent", "for_each"}
_TRIGGER_TYPES = {"manual", "new_article", "schedule"}


def pydantic_errors(error: ValidationError, prefix: tuple[str, ...] = ()) -> list[str]:
    messages = []
    for issue in error.errors():
        loc = list(issue["loc"])
        # The step and trigger unions put their tag in the path (steps.0.tool.id, trigger.schedule.daily_at); drop it
        # so paths match the document.
        loc = [part for i, part in enumerate(loc)
               if not (i >= 2 and loc[i - 2] == "steps" and isinstance(loc[i - 1], int) and part in _STEP_TYPES)
               and not (i == 1 and loc[0] == "trigger" and part in _TRIGGER_TYPES)]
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


def validate_skill(document: Any, caps: Caps = Caps(), registry: ToolRegistry | None = None) -> SkillDefinition:
    """The parsed skill, or Invalid listing every problem. A skill that lists `allowed_tools` needs the `registry` to
    check them against."""
    try:
        skill = SkillDefinition.model_validate(document)
    except ValidationError as error:
        raise Invalid(pydantic_errors(error)) from None
    errors = check_schema(skill.input_schema, "input_schema") + check_schema(skill.output_schema, "output_schema")
    if skill.limits.max_output_tokens > caps.max_token_budget:
        errors.append(f"limits.max_output_tokens: at most {caps.max_token_budget} on this platform")
    errors += _agent_errors(skill, caps, registry)
    if not errors:
        try:  # what the runner will build; a failure here would otherwise surface only when the skill is used
            skill_models(skill)
        except Exception as error:
            errors.append(f"output_schema: could not be turned into a model ({type(error).__name__})")
    if errors:
        raise Invalid(errors)
    return skill


def _agent_errors(skill: SkillDefinition, caps: Caps, registry: ToolRegistry | None) -> list[str]:
    """The limits a skill that calls tools must set, and the tools it may call."""
    limits = skill.limits
    if not skill.allowed_tools:
        return [f"limits.{name}: only for skills that call tools (allowed_tools)"
                for name in ("max_turns", "max_step_tokens") if getattr(limits, name) is not None]
    errors = [] if registry is not None else ["allowed_tools: cannot be checked without the tool registry"]
    if registry is not None:
        errors += agent_tool_errors(skill, registry, "allowed_tools")
    if limits.max_turns is None:
        errors.append("limits.max_turns: required for a skill that calls tools")
    elif limits.max_turns > caps.max_turns:
        errors.append(f"limits.max_turns: at most {caps.max_turns} on this platform")
    if limits.max_step_tokens is None:
        errors.append("limits.max_step_tokens: required for a skill that calls tools")
    else:
        if limits.max_step_tokens > caps.max_token_budget:
            errors.append(f"limits.max_step_tokens: at most {caps.max_token_budget} on this platform")
        if limits.max_output_tokens > limits.max_step_tokens:
            errors.append("limits.max_output_tokens: must not exceed limits.max_step_tokens")
    return errors


def agent_tool_errors(skill: SkillDefinition, registry: ToolRegistry, where: str) -> list[str]:
    """Each allowed tool must be registered, marked for agents, and listed once."""
    errors, seen = [], set()
    available = ", ".join(tool.name for tool in registry if tool.for_agents) or "none"
    for index, name in enumerate(skill.allowed_tools):
        tool = registry.get(name)
        if name in seen:
            errors.append(f"{where}.{index}: '{name}' is listed twice")
        elif tool is None or not tool.for_agents:
            reason = "an unknown tool" if tool is None else "not a tool agents may call"
            errors.append(f"{where}.{index}: '{name}' is {reason}; available: {available}")
        seen.add(name)
    return errors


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


@dataclass
class _Scope:
    """What a step input can reference at one point of the document."""

    inputs: dict[str, WorkflowInput]
    earlier: dict[str, dict[str, Any] | None]  # step id -> output schema (None when unknown); sub-steps only inside
    inside: dict[str, str]  # sub-step id -> its for_each, for a clearer error when referenced from outside
    item: dict[str, Any] | None = None  # the for_each item's schema ({} when unknown)


def _check(definition: WorkflowDefinition, registry: ToolRegistry, caps: Caps, skills: SkillLookup) -> list[str]:
    errors = []
    if definition.limits.token_budget > caps.max_token_budget:
        errors.append(f"limits.token_budget: at most {caps.max_token_budget} on this platform")
    if len(definition.all_steps()) > caps.max_steps:
        errors.append(f"steps: at most {caps.max_steps} steps on this platform, counting steps inside for_each")
    inputs: dict[str, WorkflowInput] = {}
    for index, item in enumerate(definition.inputs):
        if item.name in inputs:
            errors.append(f"inputs.{index}.name: '{item.name}' is used by another input")
        inputs.setdefault(item.name, item)
    errors += _trigger_errors(definition, caps)
    inside = {sub.id: step.id for step in definition.steps if step.type == "for_each" for sub in step.steps}
    scope = _Scope(inputs, {}, inside)
    ids: set[str] = set()
    for index, step in enumerate(definition.steps):
        where = f"steps.{index}"
        errors += _check_id(where, step.id, ids)
        if step.type == "for_each":
            step_errors, output_schema = _check_for_each(where, step, registry, caps, skills, scope, ids)
        else:
            step_errors, output_schema = _check_call(where, step, registry, skills, scope)
        errors += step_errors
        scope.earlier.setdefault(step.id, output_schema)
    return errors


def _trigger_errors(definition: WorkflowDefinition, caps: Caps) -> list[str]:
    """A triggered run has no one to ask for input: the trigger must supply every required input. A schedule may not
    ask for more times a day than the platform lets a workflow's trigger queue."""
    trigger = definition.trigger
    if trigger.type == "schedule":
        errors = []
        cap = caps.max_triggered_runs_per_day
        if cap and len(trigger.daily_at) > cap:
            errors.append(f"trigger.daily_at: {len(trigger.daily_at)} times a day is more than the {cap} triggered runs "
                          "a workflow may queue a day on this platform")
        try:
            validate_run_input(definition, trigger.input)
        except Invalid as invalid:
            errors += [f"trigger.{error}" for error in invalid.errors]
        return errors
    if trigger.type != "new_article":
        return []
    named = next((item for item in definition.inputs if item.name == trigger.input), None)
    if named is None:
        return [f"trigger.input: '{trigger.input}' is not an input of this workflow"]
    errors = [] if named.type == "integer" else [
        f"trigger.input: '{trigger.input}' must be an integer input to receive the article id"]
    for index, item in enumerate(definition.inputs):
        if item.required and item.name != trigger.input:
            errors.append(f"inputs.{index}.required: a workflow started by a new article can only be given the "
                          f"article id; make '{item.name}' optional")
    return errors


def _check_id(where: str, step_id: str, ids: set[str]) -> list[str]:
    if step_id in ids:
        return [f"{where}.id: '{step_id}' is used by an earlier step"]
    ids.add(step_id)
    return []


def _check_call(
    where: str, step: ToolStep | SkillStep | AgentStep, registry: ToolRegistry, skills: SkillLookup, scope: _Scope
) -> tuple[list[str], dict[str, Any] | None]:
    """Errors in a tool, skill or agent step, and the schema of its output (None when unknown)."""
    errors, output_schema = [], None
    if step.type == "tool":
        tool = registry.get(step.tool)
        if tool is None:
            errors.append(f"{where}.tool: unknown tool '{step.tool}'")
        else:
            errors += _check_step_input(where, step.input, f"tool '{tool.name}'", tool.input_schema(), scope)
            output_schema = tool.output_schema()
    else:
        skill = skills(step.skill)
        if skill is None:
            errors.append(f"{where}.skill: no saved skill '{step.skill}'")
        elif step.type == "skill" and skill.allowed_tools:
            errors.append(f"{where}.skill: skill '{skill.slug}' calls tools; use an agent step")
        elif step.type == "agent" and not skill.allowed_tools:
            errors.append(f"{where}.skill: skill '{skill.slug}' calls no tools; use a skill step")
        else:
            if step.type == "agent":  # a tool may have been removed or unmarked since the skill was saved
                errors += [f"{where}.skill: in skill '{skill.slug}', {problem}"
                           for problem in agent_tool_errors(skill, registry, "allowed_tools")]
            input_model, output_model = skill_models(skill)
            errors += _check_step_input(where, step.input, f"skill '{skill.slug}'", input_model.model_json_schema(), scope)
            output_schema = output_model.model_json_schema()
    if step.when is not None:
        errors += _check_reference(f"{where}.when.value", step.when.value, scope)
        if output_schema is not None:  # skipped steps have no output
            output_schema = _nullable(_inline(output_schema, output_schema))
    return errors, output_schema


def _check_for_each(
    where: str, step: ForEachStep, registry: ToolRegistry, caps: Caps, skills: SkillLookup, scope: _Scope, ids: set[str]
) -> tuple[list[str], dict[str, Any]]:
    errors = []
    if step.max_items > caps.max_items:
        errors.append(f"{where}.max_items: at most {caps.max_items} on this platform")
    item_schema: dict[str, Any] = {}
    try:
        reference = references.parse(step.items)
    except references.InvalidReference as error:
        reference, problem = None, str(error)
    else:
        problem = None if reference else "must be a reference to a list, e.g. $steps.<step id>.output.<field>"
    if problem is None and reference.root == "input":
        # A workflow input has a declared type but no schema for its items.
        kinds, problem = _source_types(step.items, scope)
        if problem is None and kinds is not None and not kinds <= {"array", "null"}:
            problem = f"expected a list, got {_describe(kinds)}"
    elif problem is None:
        node, root, problem = _source_node(reference, scope)
        if problem is None and node is not None:
            kinds = _types(node, root)
            if kinds is not None and not kinds <= {"array", "null"}:
                problem = f"expected a list, got {_describe(kinds)}"
            elif kinds is not None:
                item_schema = _inline(_without_null(_deref(node, root), root).get("items", {}), root)
    if problem:
        errors.append(f"{where}.items: {problem}")
    inner = _Scope(scope.inputs, dict(scope.earlier), scope.inside, item=item_schema)
    outputs: dict[str, Any] = {}
    for index, sub in enumerate(step.steps):
        sub_where = f"{where}.steps.{index}"
        errors += _check_id(sub_where, sub.id, ids)
        sub_errors, sub_schema = _check_call(sub_where, sub, registry, skills, inner)
        errors += sub_errors
        inner.earlier.setdefault(sub.id, sub_schema)
        # An item that failed has no output for the sub-steps it didn't finish.
        outputs[sub.id] = _nullable(_inline(sub_schema, sub_schema)) if sub_schema is not None else {}
    return errors, for_each_output_schema(item_schema, outputs, traces=any(sub.type == "agent" for sub in step.steps))


def for_each_output_schema(
    item_schema: dict[str, Any], outputs: dict[str, dict[str, Any]], traces: bool = False
) -> dict[str, Any]:
    """The JSON Schema of a for_each step's output (see definitions.py). `traces`: it has an agent sub-step, so its
    items carry {sub-step id: trace} (see agent.py)."""
    return {"type": "object", "required": ["items", "succeeded", "failed"], "properties": {
        "items": {"type": "array", "items": {"type": "object", "required": ["index", "item", "status", "error", "outputs"],
                                             "properties": {
            "index": {"type": "integer"},
            "item": item_schema,
            "status": {"type": "string", "enum": ["succeeded", "failed"]},
            "error": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            "outputs": {"type": "object", "properties": outputs},
            **({"traces": {"type": "object"}} if traces else {}),
        }}},
        "succeeded": {"type": "integer"},
        "failed": {"type": "integer"},
    }}


def _check_step_input(where: str, given: dict[str, Any], target: str, schema: dict[str, Any], scope: _Scope) -> list[str]:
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
            source, problem = _source_types(value, scope)
        except references.InvalidReference as error:
            errors.append(f"{field}: {error}")
            continue
        if problem:
            errors.append(f"{field}: {problem}")
            continue
        node, root = _source_shape(value, source, scope)
        problems = _misfits(node, root, properties[name], schema, target)
        if problems:
            more = f"; and {len(problems) - MAX_MISFITS} more" if len(problems) > MAX_MISFITS else ""
            errors.append(f"{field}: {'; '.join(problems[:MAX_MISFITS])}{more}")
    return errors


MAX_MISFITS = 5  # problems listed for one input; a wrongly declared list of objects can differ in every field


def _source_shape(value: Any, kinds: set[str] | None, scope: _Scope) -> tuple[dict[str, Any], dict[str, Any]]:
    """The schema of what `value` produces and the root its $refs resolve against; only its types (`kinds`, from
    _source_types) when that is all that is known."""
    reference = references.parse(value)
    if reference is None:
        return _literal_schema(references.literal(value)), {}
    if reference.root != "input":
        node, root, _ = _source_node(reference, scope)
        if node is not None:
            return node, root
    return ({"type": sorted(kinds)} if kinds is not None else {}), {}


def _literal_schema(value: Any) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": _json_type(value)}
    if isinstance(value, dict):
        schema |= {"properties": {name: _literal_schema(item) for name, item in value.items()},
                   "additionalProperties": False}
    elif isinstance(value, list):
        schema["prefixItems"] = [_literal_schema(item) for item in value]
    elif isinstance(value, str):
        schema["enum"] = [value]
    return schema


def _misfits(source: dict[str, Any], source_root: dict[str, Any], target: dict[str, Any], target_root: dict[str, Any],
             taker: str, at: str = "", depth: int = 0) -> list[str]:
    """Why a value of the `source` schema would be refused where `target` is expected, down to the fields of the objects
    in a list; [] when it fits, or when it can't be told before the run. `taker` names the tool or skill; `at` is where
    in the value, e.g. "[].item.url" (a field of each entry in a list).

    Every declared field of a source counts as present: outputs are stored with their defaults. A null that may occur
    is a problem unless the target takes null, as for a whole input. A source of several shapes is a problem only when
    none of them fits: which one comes is known only in the run, as are bounds and patterns."""
    if depth > 20:
        return []  # recursive models on both sides
    source, target = _deref(source, source_root), _deref(target, target_root)
    prefix = f"at {at}: " if at else ""
    given, expected = _types(source, source_root), _types(target, target_root)
    if given is not None and expected is not None and not _fits(given, expected):
        return [f"{prefix}expected {_describe(expected)}, got {_describe(given)}"]
    takers = _shapes(target, target_root)
    misfits: list[list[str]] = []  # per shape of the source
    for shape in _shapes(source, source_root):
        kinds = _types(shape, source_root)
        if kinds is None:
            return []
        found = []
        for candidate in takers:
            accepts = _types(candidate, target_root)
            if accepts is None or accepts & kinds - {"null"} or ("integer" in kinds and "number" in accepts):
                found.append(_shape_misfits(shape, source_root, candidate, target_root, taker, at, depth))
        if not found or not all(found):
            return []
        misfits.append(min(found, key=len))  # none of the shapes the target takes fits
    return min(misfits, key=len, default=[])


def _shape_misfits(source: dict[str, Any], source_root: dict[str, Any], target: dict[str, Any],
                   target_root: dict[str, Any], taker: str, at: str, depth: int) -> list[str]:
    """_misfits for one shape on each side."""
    prefix = f"at {at}: " if at else ""
    if "items" in target and "prefixItems" in source:
        return [problem for index, item in enumerate(source["prefixItems"])
                for problem in _misfits(item, source_root, target["items"], target_root, taker, f"{at}[{index}]", depth + 1)]
    if "items" in source and "items" in target:
        return _misfits(source["items"], source_root, target["items"], target_root, taker, f"{at}[]", depth + 1)
    if "enum" in source and "enum" in target and not any(value in target["enum"] for value in source["enum"]):
        return [f"{prefix}expected one of {_listed(target['enum'])}, got {_listed(source['enum'])}"]
    if "properties" not in source and source.get("additionalProperties") is not False:
        return []  # free-form: its fields are known only in the run
    fields, accepted = source.get("properties", {}), target.get("properties", {})
    others = target.get("additionalProperties", True)  # False, True, or a schema for fields the target doesn't name
    problems = []
    unknown = [name for name in fields if name not in accepted] if others is False else []
    if unknown:
        takes = f"it takes {_listed(accepted)}" if accepted else "its schema declares no fields for this object"
        problems.append(f"{prefix}{taker} doesn't accept {_listed(unknown)} ({takes})")
    missing = [name for name in target.get("required", []) if name not in fields]
    if missing and not source.get("additionalProperties"):
        problems.append(f"{prefix}{taker} requires {_listed(missing)}")
    for name, field in fields.items():
        inner = accepted.get(name, others if isinstance(others, dict) else None)
        if inner is not None:
            where = f"{at}.{name}" if at else name
            problems += _misfits(field, source_root, inner, target_root, taker, where, depth + 1)
    return problems


def _shapes(node: dict[str, Any], root: dict[str, Any]) -> list[dict[str, Any]]:
    """The non-null alternatives of a schema: itself, or the members of its anyOf/oneOf."""
    node = _deref(node, root)
    for key in ("anyOf", "oneOf"):
        if key in node:
            return [shape for member in node[key] for shape in _shapes(member, root)]
    return [] if node.get("type") == "null" else [node]


def _listed(names: Any) -> str:
    return ", ".join(f"'{name}'" for name in names)


def _check_reference(field: str, value: str, scope: _Scope) -> list[str]:
    try:
        reference = references.parse(value)
    except references.InvalidReference as error:
        return [f"{field}: {error}"]
    if reference is None:
        return [f"{field}: must be a reference, e.g. $steps.<step id>.output.<field>"]
    _, problem = _source_types(value, scope)
    return [f"{field}: {problem}"] if problem else []


def _source_types(value: Any, scope: _Scope) -> tuple[set[str] | None, str | None]:
    """The JSON types `value` can produce (None when unknown), or a problem with the reference."""
    reference = references.parse(value)
    if reference is None:
        return {_json_type(references.literal(value))}, None
    if reference.root == "input":
        name, *rest = reference.path
        item = scope.inputs.get(name)
        if item is None:
            return None, f"no workflow input '{name}'"
        if rest and item.type not in ("array", "object"):
            return None, f"input '{name}' is {item.type} and has no fields"
        if rest:
            return None, None  # inside a free-form array or object: unknown until the run
        return {item.type} | (set() if item.required else {"null"}), None
    node, root, problem = _source_node(reference, scope)
    if problem or node is None:
        return None, problem
    return _types(node, root), None


def _source_node(reference: references.Reference, scope: _Scope) -> tuple[dict[str, Any] | None, dict[str, Any], str | None]:
    """The schema node a reference points at and the root its $refs resolve against; None when unknown."""
    if reference.root == "input":
        name = reference.path[0]
        if name not in scope.inputs:
            return None, {}, f"no workflow input '{name}'"
        return None, {}, None  # typed by _source_types; a free-form input's contents are unknown
    if reference.root == "item":
        if scope.item is None:
            return None, {}, "$item is only available inside a for_each"
        root, where = scope.item, "the for_each item"
    else:
        if reference.step_id not in scope.earlier:
            outer = scope.inside.get(reference.step_id)
            if outer is not None:
                return None, {}, (f"'{reference.step_id}' is inside for_each '{outer}'; use "
                                  f"$steps.{outer}.output.items")
            return None, {}, f"'{reference.step_id}' is not an earlier step"
        root, where = scope.earlier[reference.step_id], f"the output of step '{reference.step_id}'"
        if root is None:
            return None, {}, None  # its unknown tool or skill is already reported
    node, problem = _walk(root, reference.path)
    if problem:
        return None, root, f"{problem} in {where}"
    return node, root, None


def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [schema, {"type": "null"}]}


def _inline(node: Any, root: dict[str, Any], expanding: frozenset[str] = frozenset()) -> Any:
    """`node` with every $ref replaced by its definition from `root`, so it can be embedded in another schema. A model
    that refers to itself is left untyped where it repeats."""
    if isinstance(node, list):
        return [_inline(item, root, expanding) for item in node]
    if not isinstance(node, dict):
        return node
    reference = node.get("$ref")
    if isinstance(reference, str):
        if reference in expanding:
            return {}
        return _inline(root.get("$defs", {}).get(reference.rsplit("/", 1)[-1], {}), root, expanding | {reference})
    return {key: _inline(value, root, expanding) for key, value in node.items() if key != "$defs"}


def _deref(node: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in node:
        node = root.get("$defs", {}).get(node["$ref"].rsplit("/", 1)[-1], {})
    return node


def _without_null(node: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    """The one non-null member of an Optional[...] schema, else the node itself."""
    members = [_deref(m, root) for m in node.get("anyOf", []) if m.get("type") != "null"]
    return members[0] if len(members) == 1 else node


def _walk(schema: dict[str, Any], path: tuple[str, ...]) -> tuple[dict[str, Any], str | None]:
    """The schema node at `path`. A field read through a value that may be null (a skipped step's output, a sub-step
    output of a failed item) may itself be null, since references resolve a missing parent to null."""
    node, through_null = schema, False
    for segment in path:
        kinds = _types(node, schema)
        through_null = through_null or (kinds is not None and "null" in kinds)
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
    return (_nullable(node) if through_null else node), None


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
