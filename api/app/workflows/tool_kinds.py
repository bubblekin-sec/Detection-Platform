"""What each tool is and what it touches, in this host's words: the `kind` and `access` that `GET /api/tools` gives the
canvas and the library (agentic workbench increment 4).

Derived here, from sets the host already keeps, rather than declared on the engine's `Tool`: the words are this
host's, and a field there would touch every registration and both porting documents. `access` states only what the
code enforces. A code tool that is in none of the sets and not named in `CODE_TOOL_ACCESS` has no access word, and
`tests/test_tool_kinds.py` fails: a new tool must say what it touches before it ships.
"""

from typing import Literal

from app.enrichment.tools import LOOKUP_TOOLS
from app.hunting.reads import PLATFORM_READ_TOOLS
from workflow_engine.assistant_tools import ASSISTANT_TOOLS

Kind = Literal["code", "data_query", "hunting_query"]
Access = Literal["computes", "reads_platform", "reads_tenant", "outside_service", "writes_draft", "asks_person"]

# The library assistant's own tools: the engine's set and this host's query-drafting ones.
HOST_ASSISTANT_TOOLS = frozenset({"list_datasets", "draft_data_query", "list_hunting_catalog", "draft_hunting_query"})
ASSISTANT_TOOL_NAMES = frozenset({tool.name for tool in ASSISTANT_TOOLS}) | HOST_ASSISTANT_TOOLS

# Code tools in none of the sets, each with what it touches.
CODE_TOOL_ACCESS: dict[str, Access] = {
    # this platform's articles, runs, rules and catalog (read-only)
    "get_article": "reads_platform",
    "article_stats": "reads_platform",
    "catalog_candidates": "reads_platform",
    "find_draft": "reads_platform",
    # only their input (and data shipped with the code, such as ATT&CK)
    "verify_quotes": "computes",
    "check_techniques": "computes",
    "coverage_report": "computes",
    "validate_sigma": "computes",
    "convert_to_kql": "computes",
    "select_indicators": "computes",
    # something a person reviews or decides
    "draft_sigma_rule": "writes_draft",
    "request_review": "asks_person",
    # the assistant's
    "list_tools": "reads_platform",
    "list_definitions": "reads_platform",
    "get_definition": "reads_platform",
    "get_definition_schema": "computes",
    "validate_definition": "reads_platform",
    "save_draft": "writes_draft",
    "propose_run": "writes_draft",
    "request_tool": "writes_draft",
    "list_datasets": "computes",
    "draft_data_query": "writes_draft",
    "list_hunting_catalog": "reads_platform",
    "draft_hunting_query": "writes_draft",
}


def tool_access(name: str, kind: Kind) -> Access | None:
    """What the tool touches; None for a code tool nobody has described (a test fails on it)."""
    if kind == "data_query":
        return "reads_platform"  # the allowlisted datasets, as a read-only role
    if kind == "hunting_query" or name in PLATFORM_READ_TOOLS:
        return "reads_tenant"
    if name in LOOKUP_TOOLS:
        return "outside_service"
    return CODE_TOOL_ACCESS.get(name)
