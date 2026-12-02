"""The JSON Schema subset skills declare their input and output in, and pydantic models built from it.

Supported, so every model provider's structured output and the engine's own validation agree on it:
  object   properties, required, description (unknown properties are always rejected)
  array    items (required), minItems, maxItems, description
  string   enum, or pattern/minLength/maxLength; description
  integer, number   minimum, maximum, description
  boolean  description
The root is an object. Anything else (`$ref`, `anyOf`, `format`, a list of types, ...) is reported as unsupported.
A property left out of `required` is optional: the model may omit it or send null, and it is stored as null.
Keep patterns to syntax that both JSON Schema (ECMA-262) and Rust `regex` read the same way: character classes,
anchors, groups, alternation and quantifiers.
"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, StrictStr, TypeAdapter, create_model

MAX_DEPTH = 6
_COMMON = {"type", "description"}
_ALLOWED = {
    "object": _COMMON | {"properties", "required", "additionalProperties"},
    "array": _COMMON | {"items", "minItems", "maxItems"},
    "string": _COMMON | {"enum", "pattern", "minLength", "maxLength"},
    "integer": _COMMON | {"minimum", "maximum"},
    "number": _COMMON | {"minimum", "maximum"},
    "boolean": _COMMON,
}


def check_schema(schema: Any, path: str) -> list[str]:
    """Problems with a skill's schema, as "path: message"; the root must be an object."""
    if not isinstance(schema, dict) or schema.get("type") != "object":
        return [f"{path}: must be a JSON Schema object with \"type\": \"object\""]
    return _check(schema, path, 0)


def _check(node: Any, path: str, depth: int) -> list[str]:
    if depth > MAX_DEPTH:
        return [f"{path}: nested more than {MAX_DEPTH} levels"]
    if not isinstance(node, dict):
        return [f"{path}: must be an object"]
    kind = node.get("type")
    if not isinstance(kind, str) or kind not in _ALLOWED:
        hint = " (a list of types is not supported: leave the property out of required to make it optional)" \
            if isinstance(kind, list) else ""
        return [f"{path}.type: must be one of {', '.join(_ALLOWED)}{hint}"]
    errors = [f"{path}.{key}: not supported (supported for {kind}: {', '.join(sorted(_ALLOWED[kind]))})"
              for key in node if key not in _ALLOWED[kind]]
    if "description" in node and not isinstance(node["description"], str):
        errors.append(f"{path}.description: must be text")
    if kind == "object":
        properties = node.get("properties", {})
        if not isinstance(properties, dict):
            return errors + [f"{path}.properties: must be an object"]
        if node.get("additionalProperties", False) is not False:
            errors.append(f"{path}.additionalProperties: only false is supported")
        required = node.get("required", [])
        if not isinstance(required, list) or any(not isinstance(name, str) or name not in properties for name in required):
            errors.append(f"{path}.required: must list names from properties")
        for name, child in properties.items():
            errors += _check(child, f"{path}.properties.{name}", depth + 1)
    elif kind == "array":
        if "items" not in node:
            errors.append(f"{path}.items: required")
        else:
            errors += _check(node["items"], f"{path}.items", depth + 1)
        errors += _check_bounds(node, path, "minItems", "maxItems", "count")
    elif kind == "string":
        if "enum" in node and (not isinstance(node["enum"], list) or not node["enum"]
                               or not all(isinstance(v, str) for v in node["enum"])):
            errors.append(f"{path}.enum: must be a non-empty list of strings")
        if "pattern" in node and not _compiles(node["pattern"]):
            errors.append(f"{path}.pattern: must be a regular expression without look-around or backreferences")
        if "enum" in node and any(key in node for key in ("pattern", "minLength", "maxLength")):
            errors.append(f"{path}.enum: can't be combined with pattern, minLength or maxLength")
        errors += _check_bounds(node, path, "minLength", "maxLength", "count")
    elif kind in ("integer", "number"):
        errors += _check_bounds(node, path, "minimum", "maximum", kind)
    return errors


def _compiles(pattern: Any) -> bool:
    """Whether pydantic, which validates the model's replies, can compile it. Its default engine (Rust `regex`) has no
    look-around or backreferences; neither belongs in a pattern a model must satisfy anyway."""
    if not isinstance(pattern, str):
        return False
    try:
        TypeAdapter(Annotated[str, Field(pattern=pattern)])
    except Exception:  # pydantic_core.SchemaError, wording varies by version
        return False
    return True


_BOUND_KINDS = {
    "count": ("a non-negative whole number", lambda v: isinstance(v, int) and v >= 0),
    "integer": ("a whole number", lambda v: isinstance(v, int)),
    "number": ("a number", lambda v: isinstance(v, (int, float))),
}


def _check_bounds(node: dict, path: str, low: str, high: str, kind: str) -> list[str]:
    label, valid = _BOUND_KINDS[kind]
    errors = [f"{path}.{key}: must be {label}" for key in (low, high)
              if key in node and (isinstance(node[key], bool) or not valid(node[key]))]
    if not errors and low in node and high in node and node[low] > node[high]:
        errors.append(f"{path}.{low}: must not exceed {high}")
    return errors


def model_from_schema(schema: dict[str, Any], name: str) -> type[BaseModel]:
    """A pydantic model accepting exactly what a checked schema describes. Dump it with by_alias=True."""
    return _object_model(schema, name)


def _object_model(node: dict[str, Any], name: str) -> type[BaseModel]:
    required = set(node.get("required", []))
    fields: dict[str, Any] = {}
    for index, (prop, child) in enumerate(node.get("properties", {}).items()):
        kind = _python_type(child, f"{name}_{prop}")
        description = child.get("description")
        # Positional field names with the property name as alias, so names like "schema" can't shadow BaseModel.
        if prop in required:
            fields[f"f{index}"] = (kind, Field(alias=prop, description=description))
        else:
            fields[f"f{index}"] = (kind | None, Field(None, alias=prop, description=description))
    return create_model(name, __config__=ConfigDict(extra="forbid", populate_by_name=False), **fields)


def _python_type(node: dict[str, Any], name: str) -> Any:
    kind = node["type"]
    if kind == "object":
        return _object_model(node, name)
    if kind == "array":
        return Annotated[list[_python_type(node["items"], f"{name}_item")],
                         Field(min_length=node.get("minItems"), max_length=node.get("maxItems"))]
    if kind == "string":
        if "enum" in node:
            return Literal[tuple(node["enum"])]
        return Annotated[StrictStr, Field(pattern=node.get("pattern"), min_length=node.get("minLength"),
                                          max_length=node.get("maxLength"))]
    if kind == "integer":
        return Annotated[StrictInt, Field(ge=node.get("minimum"), le=node.get("maximum"))]
    if kind == "number":
        return Annotated[StrictInt | StrictFloat, Field(ge=node.get("minimum"), le=node.get("maximum"))]
    return StrictBool
