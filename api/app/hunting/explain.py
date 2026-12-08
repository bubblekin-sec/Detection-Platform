"""What a hunting query sends, reads and may return, as a reviewer reads it before saving (assistant authoring 7.2).

Written from the checked document and the settings, so the editor never re-implements a check.
"""

import json
from typing import Any

from pydantic import BaseModel

from app.config import Settings
from app.hunting.client import PLATFORM_NAMES
from app.hunting.document import CheckedHuntingQuery
from app.hunting.cleaning import MAX_CELL_CHARS, MAX_OUTPUT_CHARS
from app.hunting.inputs import MAX_STRING_CHARS
from app.hunting.saved import MAX_COLUMNS, platform_row_cap, row_limit, text_sent, text_template
from app.workflows.query_explain import Callers


class TableRead(BaseModel):
    name: str
    collected: bool | None  # in Defender's telemetry inventory (TELEMETRY_TABLES); null for XSIAM, which has none


class InputRead(BaseModel):
    """One input as a reviewer reads it (assistant authoring 7.7)."""
    name: str
    type: str  # string, integer, boolean or array (a list)
    description: str | None
    constraints: str  # the bounds or the allowed values, in words
    literal: str  # how a value is written into the text sent


class HuntingExplanation(BaseModel):
    platform: str
    platform_name: str
    sent: str  # the exact text the platform receives: the reviewed query, then the row cap; with inputs, the same
    # text with `let <name> = <<name>>;` lines ahead of it, each <name> replaced by the value's literal when it runs
    inputs: list[InputRead]
    tables: list[TableRead]
    columns: list[str]  # catalog columns the text names
    warnings: list[str]
    lookback_hours: int  # sent as the query's time range; the text needs no time filter of its own
    limit: int | None  # the query's own
    row_cap: int  # HUNTING_MAX_ROWS, or the platform's own cap where lower (XSIAM: 999)
    rows: str
    timeout_seconds: float  # HUNTING_TIMEOUT_SECONDS
    notices: list[str]  # what running it means, whatever the text says
    # Saving changes what the query's callers must pass (the last notice says which): the editor shows it first
    inputs_changed: bool = False
    agents_can_call: bool  # always false: a workflow's fixed step is the only caller
    latest_version: int | None  # null for a new query
    used_by: Callers


def explain_hunting_query(checked: CheckedHuntingQuery, settings: Settings, *, latest_version: int | None,
                          used_by: Callers, latest_input_schema: Any = None) -> HuntingExplanation:
    query = checked.query
    name = PLATFORM_NAMES[query.platform]
    properties: dict[str, Any] = query.input_schema.get("properties", {})
    notices = [
        f"Runs against the live {name} tenant each time a workflow step calls it, and uses "
        + ("its query quota." if query.platform == "defender" else
           "its XQL quota (compute units). A query still running when the step's time is up is not cancelled "
           "and may go on using it."),
        _cap_notice(settings.hunting_max_calls_per_day),
        "Every string it returns is tenant data that an attacker may have written (a file name, a command line, "
        "an email subject). Results are marked untrusted; a later step's model reads them as data.",
        "These checks read names in the text; they don't parse it. Read the query itself before saving.",
    ]
    if properties:
        notices.append(
            "Its inputs come from the step that calls it, which may be wired from a model's output: each value is only "
            "ever written as a literal in a let line ahead of the query, a value that can't be is refused with nothing "
            "sent, and the values each call used are recorded with it. A string input can still choose what it "
            "compares with, such as a regular expression or a column name given to column_ifexists.")
    callers = [*used_by.workflows, *used_by.skills]
    inputs_changed = bool(latest_version is not None and callers
                          and _shape(latest_input_schema) != _shape(query.input_schema))
    if inputs_changed:
        notices.append(f"This changes the query's inputs. {', '.join(callers)} call it and get the new inputs from "
                       "their next run; a call that doesn't pass them fails.")
    return HuntingExplanation(
        platform=query.platform, platform_name=name,
        sent=text_template(query, settings) if properties else text_sent(query, settings),
        inputs=[_input(input_name, node) for input_name, node in sorted(properties.items())],
        tables=[TableRead(name=table, collected=table in settings.telemetry_inventory
                          if query.platform == "defender" else None) for table in checked.tables],
        columns=checked.columns, warnings=checked.warnings, lookback_hours=query.lookback_hours, limit=query.limit,
        row_cap=platform_row_cap(query.platform, settings),
        rows=(f"Returns at most {row_limit(query, settings):,} rows and the first {MAX_COLUMNS} columns, each text "
              f"value cut to {MAX_CELL_CHARS:,} characters and {MAX_OUTPUT_CHARS:,} characters in all; the result "
              "says `truncated` when more rows match and `columns_truncated` when columns were left out. "
              "Project only the columns a later step needs."),
        timeout_seconds=settings.hunting_timeout_seconds, notices=notices,
        agents_can_call=False, latest_version=latest_version, used_by=used_by, inputs_changed=inputs_changed)


def _shape(schema: Any) -> Any:
    """What a caller must pass: each input's name, type and allowed values or length, and which are required. A
    description or the order of `required` changes nothing for a caller."""
    if not isinstance(schema, dict):
        return schema
    properties = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    return ({name: _node_shape(node) for name, node in properties.items() if isinstance(node, dict)},
            frozenset(schema.get("required") or []))


def _node_shape(node: dict[str, Any]) -> tuple:
    items = node.get("items")
    return (node.get("type"), json.dumps(node.get("enum")), node.get("maxLength"), node.get("minItems"),
            node.get("maxItems"), _node_shape(items) if isinstance(items, dict) else None)


_LITERALS = {"string": 'a KQL verbatim string, @"…", each " doubled', "integer": "long(N)",
             "boolean": "true or false"}


def _input(name: str, node: dict[str, Any]) -> InputRead:
    kind = node["type"]
    if kind == "array":
        items = node["items"]
        constraints = (f"a list of {node['minItems']} to {node['maxItems']} values, each "
                       f"{_constraints(items)}")
        literal = f"pack_array(...) of {_LITERALS[items['type']]} for each value, for `x in ({name})`"
    else:
        constraints, literal = _constraints(node), _LITERALS[kind]
    return InputRead(name=name, type=kind, description=node.get("description"), constraints=constraints,
                     literal=literal)


def _constraints(node: dict[str, Any]) -> str:
    kind = node["type"]
    if kind == "string" and "enum" in node:
        return "one of " + ", ".join(json.dumps(value, ensure_ascii=False) for value in node["enum"])
    if kind == "string":
        return (f"at most {node.get('maxLength', MAX_STRING_CHARS):,} characters, with no control or line-breaking "
                "character")
    return "a whole number that fits in 64 bits" if kind == "integer" else "true or false"


def _cap_notice(limit: int) -> str:
    if limit == 0:
        return ("Calls to security platforms are turned off on this platform (HUNTING_MAX_CALLS_PER_DAY=0): a step "
                "that calls this fails without sending anything.")
    return (f"Every call is recorded, and at most {limit:,} security platform calls a day are sent across all saved "
            "hunting queries and platform reads such as defender_alerts (HUNTING_MAX_CALLS_PER_DAY); a step past that "
            "fails without sending.")
