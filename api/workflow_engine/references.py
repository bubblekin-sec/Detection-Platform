"""Parsing and resolving step input references ("$input.x", "$steps.a.output.y", "$item.z"). See definitions.py."""

from dataclasses import dataclass
from typing import Any, Literal


class InvalidReference(ValueError):
    """A string that starts with "$" but is not a valid reference."""


@dataclass(frozen=True)
class Reference:
    root: Literal["input", "steps", "item"]
    step_id: str | None  # set when root == "steps"
    path: tuple[str, ...]  # within the run input (first segment is the input name), the step output or the item


def parse(value: Any) -> Reference | None:
    """The reference in `value`, or None for a literal. Raises InvalidReference for a malformed reference."""
    if not isinstance(value, str) or not value.startswith("$") or value.startswith("$$"):
        return None
    parts = value[1:].split(".")
    if any(part == "" for part in parts):
        raise InvalidReference(f"'{value}' has an empty segment")
    if parts[0] == "input" and len(parts) >= 2:
        return Reference("input", None, tuple(parts[1:]))
    if parts[0] == "steps" and len(parts) >= 3 and parts[2] == "output":
        return Reference("steps", parts[1], tuple(parts[3:]))
    if parts[0] == "item":
        return Reference("item", None, tuple(parts[1:]))
    raise InvalidReference(
        f"'{value}' is not a reference: use $input.<name>, $steps.<step id>.output or (in a for_each) $item, or write "
        "$$ for a literal $"
    )


def literal(value: Any) -> Any:
    """A literal input value as the tool receives it ("$$x" becomes "$x")."""
    return value[1:] if isinstance(value, str) and value.startswith("$$") else value


_NO_ITEM = object()


def resolve(value: Any, run_input: dict[str, Any], outputs: dict[str, Any], item: Any = _NO_ITEM) -> Any:
    """The value a step input receives. A missing key along the path resolves to None (an optional input not given),
    as does the output of a step that was skipped."""
    reference = parse(value)
    if reference is None:
        return literal(value)
    if reference.root == "item":
        if item is _NO_ITEM:  # validation keeps $item inside for_each; a stored document that bypassed it fails loudly
            raise InvalidReference(f"'{value}' is only available inside a for_each")
        current = item
    else:
        current = run_input if reference.root == "input" else outputs.get(reference.step_id)
    for segment in reference.path:
        if isinstance(current, dict):
            current = current.get(segment)
        elif isinstance(current, list) and segment.isdigit() and int(segment) < len(current):
            current = current[int(segment)]
        else:
            return None
    return current
