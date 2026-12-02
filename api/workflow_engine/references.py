"""Parsing and resolving step input references ("$input.x", "$steps.a.output.y"). See definitions.py."""

from dataclasses import dataclass
from typing import Any, Literal


class InvalidReference(ValueError):
    """A string that starts with "$" but is not a valid reference."""


@dataclass(frozen=True)
class Reference:
    root: Literal["input", "steps"]
    step_id: str | None  # set when root == "steps"
    path: tuple[str, ...]  # within the run input (first segment is the input name) or the step output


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
    raise InvalidReference(
        f"'{value}' is not a reference: use $input.<name> or $steps.<step id>.output, or write $$ for a literal $"
    )


def literal(value: Any) -> Any:
    """A literal input value as the tool receives it ("$$x" becomes "$x")."""
    return value[1:] if isinstance(value, str) and value.startswith("$$") else value


def resolve(value: Any, run_input: dict[str, Any], outputs: dict[str, Any]) -> Any:
    """The value a step input receives. A missing key along the path resolves to None (an optional input not given)."""
    reference = parse(value)
    if reference is None:
        return literal(value)
    current = run_input if reference.root == "input" else outputs.get(reference.step_id)
    for segment in reference.path:
        if isinstance(current, dict):
            current = current.get(segment)
        elif isinstance(current, list) and segment.isdigit() and int(segment) < len(current):
            current = current[int(segment)]
        else:
            return None
    return current
