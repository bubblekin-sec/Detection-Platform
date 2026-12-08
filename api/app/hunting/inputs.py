"""Typed inputs for saved Defender XDR hunting queries (assistant authoring decision 23, increment 7.7): each value is
written as one `let` line ahead of the reviewed text, never spliced into it.

KQL has no parameter binding in the hunting API, and a fixed step's input can be wired from a model's output, so the
rendering is the boundary. Only literals are ever written: a string as a KQL verbatim string (`@"..."`, each `"`
doubled; a verbatim string has no backslash escapes, so there is one rule to trust), an integer as `long(N)` inside
the int64 range, a boolean as `true` or `false`, a list of strings or integers (7.7.4) as `pack_array(...)` of those
literals, for `x in (name)`. A string holding a control, format or separator character (newline and tab included)
is refused, and nothing is sent. All of a query's inputs may add at most MAX_INPUT_CHARS to it. Every rendered
string is checked once more against the checks' own lexer (app/detection/kql_schema.py `strip`), which must see one
closed string. The round trip of hostile values is proved on the Kusto emulator (tests/test_hunting_emulator.py).

XSIAM takes no inputs: XQL has no `let` to bind them to, so a value would have to be spliced into the query.
Must not import app.workflows (app.workflows imports app.hunting).
"""

import json
import re
from typing import Any

from app.detection.kql_schema import strip
from app.text import invisible
from workflow_engine.schemas import check_schema

MAX_INPUTS = 10
MAX_STRING_CHARS = 1000
NAME_PATTERN = re.compile(r"[a-z][a-z0-9_]{0,39}")
LONG_MIN, LONG_MAX = -(2**63 - 1), 2**63 - 1  # -2**63 is left out: KQL may read it as minus an overflowing number
TYPES = ("string", "integer", "boolean", "array")
MAX_ITEMS = 100  # values in one list input
# The most characters all of a query's let lines may add to it. Ten 1,000-character strings with 40-character names
# (the most 7.7.2 allowed) come to 20,520, so every scalar schema saved before lists stays within it
MAX_INPUT_CHARS = 21_000
# KQL keywords, type names, literals and operators a name must not be (from memory; lowercase, as names are)
RESERVED = frozenset({
    "and", "or", "not", "in", "has", "contains", "startswith", "endswith", "matches", "regex", "between", "by", "on",
    "with", "of", "to", "step", "from", "let", "set", "declare", "pattern", "alias", "restrict", "access",
    "query_parameters", "true", "false", "null", "print", "range", "union", "join", "lookup", "kind", "where",
    "project", "extend", "summarize", "take", "limit", "top", "sort", "order", "count", "distinct", "render", "as",
    "asc", "desc", "nulls", "first", "last", "dynamic", "datetime", "timespan", "string", "int", "long", "real",
    "bool", "boolean", "guid", "decimal", "double", "typeof", "materialize", "toscalar", "view", "invoke",
    "evaluate", "search", "find", "parse", "mv", "serialize", "sample", "getschema", "fork", "facet", "datatable",
    "externaldata", "cluster", "database", "table", "now", "ago",
    # operator words, parts of hyphenated operators, join kinds and options, which a lexical read would mistake
    # for a use of the input
    "filter", "make", "series", "away", "rename", "reorder", "keep", "expand", "apply", "nested", "others", "kv",
    "inner", "innerunique", "outer", "leftouter", "rightouter", "fullouter", "leftanti", "rightanti", "leftsemi",
    "rightsemi", "anti", "semi", "hint", "partition", "scan", "isfuzzy", "with_itemindex", "withsource",
    "bagexpansion", "has_cs", "has_any", "has_all", "hasprefix", "hassuffix", "hasprefix_cs", "hassuffix_cs",
    "contains_cs", "startswith_cs", "endswith_cs", "nothas", "notcontains", "notcontains_cs", "notbetween",
    "notstartswith", "notendswith", "matches",
})
_UNSUPPORTED = ("pattern", "minLength", "minimum", "maximum")  # accepted by check_schema, not enforced here yet
_XSIAM = ("input_schema: XSIAM queries take no inputs: XQL has no let statement to bind them to, so a value would have "
          "to be spliced into the query")


class InputValueError(ValueError):
    """A value that can't be written as a literal; the message is "input.<name>: <reason>" and nothing is sent."""


def check_input_schema(schema: Any, body: str, platform: str) -> list[str]:
    """Problems with an input schema for a hunting query whose reviewed text is `body`, as "path: message"."""
    errors = check_schema(schema, "input_schema")
    if errors:
        return errors
    properties: dict[str, Any] = schema.get("properties", {})
    if not properties:
        return []
    if platform == "xsiam":
        return [_XSIAM]
    if len(properties) > MAX_INPUTS:
        errors.append(f"input_schema.properties: at most {MAX_INPUTS} inputs")
    required = set(schema.get("required", []))
    code = strip(body)
    for name, node in properties.items():
        path = f"input_schema.properties.{name}"
        if not NAME_PATTERN.fullmatch(name):
            errors.append(f"{path}: a name is a lowercase letter, then up to 39 lowercase letters, digits or "
                          "underscores")
            continue
        if name in RESERVED:
            errors.append(f"{path}: '{name}' is a KQL word; choose another name")
            continue
        if name not in required:
            errors.append(f"{path}: every input is required (list it in input_schema.required)")
        if node.get("type") == "array":
            errors.extend(_list_problems(path, node))
        else:
            errors.extend(_scalar_problems(path, node, TYPES))
        errors.extend(f"{path}: {problem}" for problem in _use_problems(name, code))
    if not errors and (most := sum(len(f"let {name} = ;") + 1 + _most_chars(node)  # + 1: the line's end
                                   for name, node in properties.items())) > MAX_INPUT_CHARS:
        errors.append(f"input_schema: the inputs could add up to {most:,} characters to the query; at most "
                      f"{MAX_INPUT_CHARS:,} (lower a maxLength or a maxItems)")
    return errors


def _scalar_problems(path: str, node: dict[str, Any], types: tuple[str, ...]) -> list[str]:
    errors = []
    kind = node.get("type")
    unsupported = [key for key in _UNSUPPORTED if key in node]
    if unsupported:
        errors.append(f"{path}: {', '.join(unsupported)} can't be used on a hunting query input yet")
    if kind not in types:
        allowed = "an input is a string, an integer, a boolean or a list" if types == TYPES else (
            "a list holds strings or integers")
        errors.append(f"{path}: {allowed}")
    elif kind == "string" and "enum" in node:
        errors.extend(f"{path}.enum: {problem}" for value in node["enum"] if (problem := _string_problem(value)))
    elif kind == "string" and not 1 <= node.get("maxLength", 0) <= MAX_STRING_CHARS:
        errors.append(f"{path}: a string needs a maxLength of at most {MAX_STRING_CHARS:,}, or an enum")
    return errors


def _list_problems(path: str, node: dict[str, Any]) -> list[str]:
    """A list (assistant authoring 7.7.4): of strings or integers, from 1 to at most MAX_ITEMS of them."""
    errors = []
    if not isinstance(node.get("minItems"), int) or node["minItems"] < 1:
        errors.append(f"{path}: a list needs a minItems of at least 1 (an empty list would match nothing)")
    if not isinstance(node.get("maxItems"), int) or not 1 <= node["maxItems"] <= MAX_ITEMS:
        errors.append(f"{path}: a list needs a maxItems of at most {MAX_ITEMS}")
    return errors + _scalar_problems(f"{path}.items", node.get("items") or {}, ("string", "integer"))


def _most_chars(node: dict[str, Any]) -> int:
    """The most characters a value of this input could write (a string twice its length: every `"` doubled)."""
    kind = node.get("type")
    if kind == "array":
        return node.get("maxItems", MAX_ITEMS) * (_most_chars(node.get("items") or {}) + 2) + 12
    if kind == "string":
        longest = max((len(value) for value in node["enum"]), default=0) if "enum" in node else node.get(
            "maxLength", MAX_STRING_CHARS)
        return 2 * longest + 3
    return 26 if kind == "integer" else 5


def _use_problems(name: str, code: str) -> list[str]:
    """How the body (strings and comments removed) misuses an input's name: binding it again, calling it, or never
    reading it."""
    word = re.escape(name)
    problems = []
    bound = [
        rf"\blet\s+{word}\s*=",  # let host = ...
        rf"(?<![\w.$-]){word}\s*=(?![=~])",  # extend host = ..., project host=..., summarize host = ...
        rf"\(([^()]*,)?\s*{word}\s*(,[^()]*)?\)\s*=(?![=~])",  # extend (a, host) = ..., summarize (T, host) = ...
        rf"\bas\b(?:\s*[a-z_.]+\s*=\s*\w+)*\s+{word}\b",  # as host, as hint.materialized=true host
        rf"\b(?:withsource|with_itemindex)\s*=\s*{word}\b",
        rf"\bparse(?:-where|-kv)?\b[^|;]*\bwith\b[^|;]*(?<![\w.$]){word}\b",  # parse X with * "a" host ...
        rf"\brange\s+{word}\b",
        rf"[(,]\s*{word}\s*:",  # a let function's or datatable's parameter
    ]
    if any(re.search(pattern, code) for pattern in bound):
        problems.append(f"the query binds '{name}' again, which would hide the input")
    if re.search(rf"(?<![\w.$]){word}\s*\(", code):
        problems.append(f"the query calls '{name}(' as a function")
    if not re.search(rf"(?<![\w.$-]){word}\b(?!\s*\()(?!-)", code):  # make-series is no read of `make`
        problems.append(f"the query never reads '{name}'; a reviewer would think it filters")
    return problems


def _string_problem(value: Any, max_length: int = MAX_STRING_CHARS) -> str | None:
    if not isinstance(value, str):
        return "must be text"
    if len(value) > max_length:
        return f"at most {max_length:,} characters"
    if any(invisible(char) or char in "\n\t" for char in value):
        return "a control, format or line-separating character (a newline or tab included) is not allowed"
    if "```" in value or "~~~" in value:  # the checks refuse KQL's multi-line string anywhere, a string included
        return "``` or ~~~ is not allowed"
    return None


def literal(name: str, node: dict[str, Any], value: Any) -> str:
    """The value as a KQL literal of the input's type. Raises InputValueError."""
    kind = node.get("type")
    if kind == "string":
        if "enum" in node and value not in node["enum"]:
            allowed = ", ".join(json.dumps(item, ensure_ascii=False) for item in node["enum"])
            raise InputValueError(f"input.{name}: must be one of {allowed}")
        problem = _string_problem(value, node.get("maxLength", MAX_STRING_CHARS))
        if problem:
            raise InputValueError(f"input.{name}: {problem}")
        written = '@"' + value.replace('"', '""') + '"'
        if strip(written) != '""':  # the checks' own lexer must see one closed string
            raise InputValueError(f"input.{name}: can't be written as a single string")
        return written
    if kind == "integer":
        if type(value) is not int or not LONG_MIN <= value <= LONG_MAX:
            raise InputValueError(f"input.{name}: must be a whole number from {LONG_MIN} to {LONG_MAX}")
        return f"long({value})"
    if kind == "boolean":
        if type(value) is not bool:
            raise InputValueError(f"input.{name}: must be true or false")
        return "true" if value else "false"
    if kind == "array":  # each item as its own literal, so a list needs no rule of its own
        items = node.get("items") or {}
        if type(value) is not list or not node.get("minItems", 1) <= len(value) <= node.get("maxItems", MAX_ITEMS):
            raise InputValueError(f"input.{name}: must be a list of {node.get('minItems', 1)} to "
                                  f"{node.get('maxItems', MAX_ITEMS)} values")
        if items.get("type") not in ("string", "integer"):
            raise InputValueError(f"input.{name}: a list holds strings or integers")
        return "pack_array(" + ", ".join(literal(f"{name}.{index}", items, item)
                                         for index, item in enumerate(value)) + ")"
    raise InputValueError(f"input.{name}: an input is a string, an integer, a boolean or a list")


def render_lets(schema: dict[str, Any], values: dict[str, Any]) -> str:
    """One `let name = <literal>;` line for each input, in the order of their names (a stored schema is JSONB, which
    may reorder its keys; sorting keeps what a reviewer saw and what a run sends alike). Raises InputValueError when a
    value is missing, extra or can't be written."""
    properties: dict[str, Any] = schema.get("properties", {})
    extra = set(values) - set(properties)
    if extra:  # the keys are the caller's, maybe a model's: counted, never echoed
        raise InputValueError(f"input: {len(extra)} value{'s' if len(extra) > 1 else ''} the query doesn't take")
    lines = []
    for name, node in sorted(properties.items()):
        if name not in values:
            raise InputValueError(f"input.{name}: required")
        lines.append(f"let {name} = {literal(name, node, values[name])};\n")
    return "".join(lines)


def neutral_lets(schema: dict[str, Any]) -> str:
    """The lines as they will be sent, with a harmless value of each type, for checking the text they precede."""
    return render_lets(schema, {name: _neutral(node) for name, node in schema.get("properties", {}).items()})


def template_lets(schema: dict[str, Any]) -> str:
    """The lines with `<name>` where each value goes: for a reviewer to read, never sent."""
    return "".join(f"let {name} = <{name}>;\n" for name in sorted(schema.get("properties", {})))


def _neutral(node: dict[str, Any]) -> Any:
    kind = node.get("type")
    if kind == "string":
        return node["enum"][0] if node.get("enum") else ""
    if kind == "array":
        return [_neutral(node.get("items") or {})]
    return 0 if kind == "integer" else False
