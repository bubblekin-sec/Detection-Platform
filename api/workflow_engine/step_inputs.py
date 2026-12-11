"""What a step of a run was given, worked out again from what the run stored.

The runner builds a step's input from three things, all stored and none ever changed: the run's pinned workflow
version, the run input and the outputs of the steps before it. The input itself is not stored. `step_input` resolves
it again through the two functions below, which are the ones the runner calls, so a host can show it for any run.

It is the input as wired: each field after its reference was resolved. A tool applies its own defaults afterwards and
tools are not pinned to a run, so a default that changed since is not reflected here.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Protocol

from workflow_engine import references
from workflow_engine.definitions import AgentStep, ForEachStep, SkillStep, ToolStep, WorkflowDefinition

NO_ITEM = object()  # the step is not inside a for_each (an item may itself be None)
Resolve = Callable[[Any], Any]


def resolver(run_input: dict[str, Any], outputs: dict[str, Any], item: Any = NO_ITEM) -> Resolve:
    """Resolves one step's references: against the run input, the outputs of the steps before it and, inside a
    for_each, the item."""
    if item is NO_ITEM:
        return lambda value: references.resolve(value, run_input, outputs)
    return lambda value: references.resolve(value, run_input, outputs, item)


def wired_input(step: ToolStep | SkillStep | AgentStep, resolve: Resolve) -> dict[str, Any]:
    """The input a tool, skill or agent step is given, before the tool or skill checks it."""
    return {field: resolve(value) for field, value in step.input.items()}


class StoredStep(Protocol):
    """A step result as stored (store.StepResult)."""

    step_id: str
    item_key: str
    output: Any


@dataclass(frozen=True)
class Decision:
    """A step's `when`: the reference, the value it resolved to and whether the condition held."""

    reference: str
    compared: Any
    held: bool


@dataclass(frozen=True)
class StepInput:
    step_id: str
    item_key: str
    type: str
    # As wired. A for_each's is {"items": <what its reference resolved to>}. None for a step its `when` skipped (it
    # received none), and when `error` is set.
    input: dict[str, Any] | None
    in_loop: bool  # a for_each sub-step: `item` is this run of it
    item: Any
    when: Decision | None
    error: str | None  # a reference that can't be resolved, as the runner would have reported it


def step_input(
    definition: WorkflowDefinition, run_input: dict[str, Any] | None, results: Iterable[StoredStep], step_id: str,
    item_key: str = "",
) -> StepInput:
    """What `step_id` was given in the run these `results` belong to; `item_key` picks the item for a for_each
    sub-step. `definition` is the run's pinned workflow version. Raises LookupError when the workflow has no such
    step or the step did not start in this run."""
    stored = {(result.step_id, result.item_key): result for result in results}
    run_input = dict(run_input or {})
    outputs: dict[str, Any] = {}  # as the runner had them: top-level steps before this one (a skipped step's is None)
    for step in definition.steps:
        if step.id == step_id:
            if item_key != "":
                raise LookupError(f"'{step_id}' is not inside a for_each, so it has no item {item_key}")
            if (step_id, "") not in stored:
                raise LookupError(f"'{step_id}' did not start in this run")
            resolve = resolver(run_input, outputs)
            if step.type == "for_each":
                return _loop(step, resolve)
            return _call(step, "", resolve, False, None)
        if step.type == "for_each":
            sub_index = next((index for index, sub in enumerate(step.steps) if sub.id == step_id), None)
            if sub_index is not None:
                return _sub_step(step, sub_index, item_key, run_input, outputs, stored)
        if (step.id, "") in stored:
            outputs[step.id] = stored[(step.id, "")].output
    raise LookupError(f"this run's workflow version has no step '{step_id}'")


def _sub_step(
    loop: ForEachStep, sub_index: int, item_key: str, run_input: dict[str, Any], outputs: dict[str, Any],
    stored: dict[tuple[str, str], StoredStep],
) -> StepInput:
    sub = loop.steps[sub_index]
    if item_key == "":
        raise LookupError(f"'{sub.id}' runs once per item of '{loop.id}': name the item")
    if (sub.id, item_key) not in stored:
        raise LookupError(f"'{sub.id}' did not start for item {item_key} in this run")
    try:
        items = resolver(run_input, outputs)(loop.items)
    except references.InvalidReference as invalid:
        return _unresolved(sub, item_key, True, str(invalid))
    index = int(item_key) if item_key.isdecimal() else -1
    if not isinstance(items, list) or not 0 <= index < len(items):
        return _unresolved(sub, item_key, True, f"item {item_key} of '{loop.id}' can't be worked out again from "
                                                 f"'{loop.items}'")
    item_outputs = dict(outputs)  # plus this item's earlier sub-steps, as in the runner's loop
    for earlier in loop.steps[:sub_index]:
        if (earlier.id, item_key) in stored:
            item_outputs[earlier.id] = stored[(earlier.id, item_key)].output
    return _call(sub, item_key, resolver(run_input, item_outputs, items[index]), True, items[index])


def _loop(step: ForEachStep, resolve: Resolve) -> StepInput:
    """A list that resolved to null (it came from a skipped step) is given as null; the runner ran no items for it."""
    try:
        items = resolve(step.items)
    except references.InvalidReference as invalid:
        return StepInput(step.id, "", step.type, None, False, None, None, str(invalid))
    return StepInput(step.id, "", step.type, {"items": items}, False, None, None, None)


def _call(step: ToolStep | SkillStep | AgentStep, item_key: str, resolve: Resolve, in_loop: bool, item: Any) -> StepInput:
    """In the runner's order: the condition first, and a step it skips is given nothing."""
    try:
        when = None
        if step.when is not None:
            compared = resolve(step.when.value)
            when = Decision(step.when.value, compared, step.when.holds(compared))
        given = wired_input(step, resolve) if when is None or when.held else None
    except references.InvalidReference as invalid:
        return _unresolved(step, item_key, in_loop, str(invalid), item)
    return StepInput(step.id, item_key, step.type, given, in_loop, item, when, None)


def _unresolved(step: ToolStep | SkillStep | AgentStep, item_key: str, in_loop: bool, error: str,
                item: Any = None) -> StepInput:
    return StepInput(step.id, item_key, step.type, None, in_loop, item, None, error)
