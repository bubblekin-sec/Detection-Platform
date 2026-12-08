"""The assistant's hunting query tools (assistant authoring increment 7.9): it reads the catalog and drafts a query.

`list_hunting_catalog` says what a hunting query may read on a platform and the rules its text must follow;
`draft_hunting_query` checks a document exactly as saving would, with an unknown column an error (decision 22: the
assistant is likelier than a person to have invented it), and stores it as a `hunting_query` draft in the engine's
`wf_drafts`, a kind the engine stores and never reads (workflow_engine/PORTING.md, "Assistant tools"). Neither saves
a version, sends a query or runs anything: a person opens the draft in the hunting query editor, where "What saving
approves" shows the exact text sent, and only saving it there lets a workflow's fixed step run it against the tenant.
"""

from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.detection.kql_schema import TABLES
from app.hunting.document import MAX_QUERY_CHARS
from app.hunting.inputs import MAX_INPUT_CHARS, MAX_INPUTS, MAX_ITEMS, MAX_STRING_CHARS
from app.hunting.saved import (check_saved_hunting_query, latest_hunting_queries, latest_hunting_query,
                               platform_row_cap)
from app.hunting.xql_catalog import DATASETS
from app.hunting.xql_check import STAGES
from app.workflows.saved_queries import SavedQueryRegistry
from workflow_engine import Invalid, ToolContext, ToolError
from workflow_engine.store import Draft, Run

HUNTING_QUERY_DRAFT = "hunting_query"  # a wf_drafts kind of this host's, beside data_query
MAX_TABLES_LISTED = 10  # tables whose columns one call returns
MAX_SAVED_LISTED = 100  # saved queries summarised in one call; the engine refuses a result over 60,000 characters
MAX_SAVED_DOCUMENTS = 3  # saved documents one call returns whole (each up to about 10,000 characters)
MAX_SUMMARY_CHARS = 200  # of a saved query's description in the list

_FORMAT = (
    "A hunting query is a JSON object: name (a tool name: lowercase letters, digits and underscores), description, "
    "platform (\"defender\" for Microsoft Defender XDR, written in KQL; \"xsiam\" for Cortex XSIAM, written in XQL), "
    f"query (the text, at most {MAX_QUERY_CHARS:,} characters, one query, which a person reviews before anything runs "
    "it), lookback_hours (sent to the platform as the time range: the text needs no time filter of its own; at most "
    "{max_lookback} here), optional limit (rows; at most {row_cap} are returned whatever it says), and for Defender "
    "only an optional "
    "input_schema (a JSON Schema object). The row cap is added after the last line, so end the query without a "
    "final ';'. A name that is saved already makes the draft a new version of that query, replacing it whole."
)
_INPUTS = (
    f"Inputs (Defender only): at most {MAX_INPUTS}, every one in required; each a string with a maxLength of at most "
    f"{MAX_STRING_CHARS:,} or an enum, an integer, a boolean, or a list (type array, minItems at least 1, maxItems at "
    f"most {MAX_ITEMS}) of strings or integers; no pattern, minLength, minimum or maximum; together at most "
    f"{MAX_INPUT_CHARS:,} characters. Names are lowercase letters, digits and underscores starting with a letter, not "
    "a KQL word. The query uses each input by its name as a value (DeviceName =~ host, FileName in~ (images)), never "
    "binds or calls it. Each value the calling step passes, perhaps from a model's output, is written as a literal "
    "in a let line ahead of the query, never spliced into it. XSIAM queries take no inputs."
)
_KQL_RULES = [
    "One query: only let statements may come before it.",
    "No management commands (a statement starting with '.').",
    "Not allowed: externaldata, external_table, evaluate (plugins), materialized_view, stored_query_result, search, "
    "find, fork, facet; cluster(, database(, workspace(, app(, adx(, arg(, table(.",
    "No union with a wildcard (union * or Name*): name each table. No bracket-quoted names (['name']) as tables.",
    "No call to a capitalised function the query doesn't define with let, except Defender's own FileProfile, "
    "DeviceFromIP, AssignedIPAddresses and SeenBy.",
    "No ``` or ~~~ anywhere, and no control or invisible characters; names and operators are ASCII.",
    "Read only tables this catalog lists and their columns: an unknown column refuses the draft.",
]
_XQL_RULES = [
    "One query starting with dataset = <name>, dataset in (<names>) or preset = <name>; no ';'.",
    f"Stages: {', '.join(sorted(STAGES))}. target, call, config and datamodel are refused anywhere.",
    "Strings are double-quoted on one line; a backslash takes the next character and \\\" is refused; two strings "
    "side by side are refused. Comments are //. No block comments, backticks or single quotes outside strings.",
    "Parentheses must balance. Read only datasets this catalog lists and their fields: an unknown field refuses the "
    "draft.",
]


class ListHuntingCatalogInput(BaseModel):
    platform: Literal["defender", "xsiam"] = Field("defender", description="defender (KQL) or xsiam (XQL).")
    tables: list[str] = Field(default_factory=list, max_length=MAX_TABLES_LISTED, description=(
        "Tables (Defender) or datasets (XSIAM) whose columns you need; empty lists them all without columns."))
    saved: list[str] = Field(default_factory=list, max_length=MAX_SAVED_DOCUMENTS, description=(
        "Saved hunting queries, on either platform, whose whole latest document you need, to reuse or change one."))


class TableInfo(BaseModel):
    name: str
    collected: bool | None = Field(description="In this platform's telemetry inventory (TELEMETRY_TABLES); a table "
                                               "outside it may return nothing. Null for XSIAM, which has none.")
    column_count: int
    columns: list[str] | None = Field(description="Only for the tables asked for by name.")


class SavedHuntingQuerySummary(BaseModel):
    name: str
    version: int
    platform: str
    description: str = Field(description=f"Cut at {MAX_SUMMARY_CHARS} characters.")


class SavedHuntingQueryInfo(BaseModel):
    name: str
    version: int
    document: dict[str, Any] = Field(description="Its latest saved version: start from this to change it.")


class ListHuntingCatalogOutput(BaseModel):
    platform: str
    document_format: str
    inputs: str
    rules: list[str] = Field(description="What the checks refuse in the text; a draft that breaks one is refused.")
    tables: list[TableInfo]
    saved_queries: list[SavedHuntingQuerySummary] = Field(description=(
        "Saved hunting queries on both platforms, by name; only when no tables or saved queries are asked for, so a "
        "call for columns stays small. Ask for one by name in saved for its document."))
    saved_queries_truncated: bool = Field(False, description=f"More than {MAX_SAVED_LISTED} are saved; only the "
                                                             "first, by name, are listed.")
    saved_documents: list[SavedHuntingQueryInfo] = Field(description="The saved queries asked for in saved.")


class DraftHuntingQueryInput(BaseModel):
    document: dict[str, Any] = Field(description="The whole hunting query document.")
    note: str = Field("", max_length=300, description="What the query finds, or what changed, for the reviewer.")


class DraftHuntingQueryOutput(BaseModel):
    draft_id: int
    name: str
    base_version: int | None = Field(description="The saved version it would replace; null for a new query.")
    note: str


def list_hunting_catalog(session: Session, settings: Settings, given: ListHuntingCatalogInput) -> ListHuntingCatalogOutput:
    defender = given.platform == "defender"
    catalog = {name: sorted(columns) for name, columns in TABLES.items()} if defender else {
        name: sorted(fields) for name, fields in DATASETS.items()}
    unknown = [name for name in given.tables if name not in catalog]
    if unknown:
        raise ToolError(f"Not in the {'Defender XDR' if defender else 'XSIAM'} catalog: {', '.join(unknown)}. "
                        "Call list_hunting_catalog without tables for the list.")
    documents = []
    for name in dict.fromkeys(given.saved):
        version = latest_hunting_query(session, name)
        if version is None:
            raise ToolError(f"No saved hunting query is named {name}. Call list_hunting_catalog without tables or "
                            "saved for their names.")
        documents.append(SavedHuntingQueryInfo(name=version.name, version=version.version, document=version.document))
    wanted = set(given.tables)
    summaries = [] if wanted or documents else latest_hunting_queries(session)
    collected = settings.telemetry_inventory
    return ListHuntingCatalogOutput(
        platform=given.platform, inputs=_INPUTS, rules=_KQL_RULES if defender else _XQL_RULES,
        document_format=_FORMAT.format(max_lookback=f"{settings.hunting_max_lookback_hours:,} hours",
                                       row_cap=f"{platform_row_cap(given.platform, settings):,}"),
        tables=[TableInfo(name=name, collected=(name in collected) if defender else None, column_count=len(columns),
                          columns=columns if name in wanted else None) for name, columns in sorted(catalog.items())],
        saved_queries=[SavedHuntingQuerySummary(
            name=version.name, version=version.version, platform=version.document.get("platform", ""),
            description=_cut(version.document.get("description", ""))) for version in summaries[:MAX_SAVED_LISTED]],
        saved_queries_truncated=len(summaries) > MAX_SAVED_LISTED, saved_documents=documents)


def _cut(text: str) -> str:
    return text if len(text) <= MAX_SUMMARY_CHARS else text[:MAX_SUMMARY_CHARS - 1] + "…"


def draft_hunting_query(session: Session, registry: SavedQueryRegistry, settings: Settings,
                        given: DraftHuntingQueryInput, author: str, run_id: int | None, now) -> DraftHuntingQueryOutput:
    """Store a query that passes every save check, an unknown column included, as a draft; refuse one that doesn't
    with every problem."""
    try:
        checked = check_saved_hunting_query(session, given.document, registry.code_tool_names(), settings,
                                            assistant=True)
    except Invalid as invalid:
        raise ToolError("Not saved; fix these and call draft_hunting_query again: " + "; ".join(invalid.errors)) from None
    query = checked.query
    latest = latest_hunting_query(session, query.name)
    draft = Draft(kind=HUNTING_QUERY_DRAFT, slug=query.name, name=query.name, document=query.model_dump(mode="json"),
                  note=given.note.strip(), author=author, base_version=latest.version if latest else None,
                  run_id=run_id, created_at=now)
    session.add(draft)
    session.commit()
    warnings = f" The checks warn: {'; '.join(checked.warnings)}." if checked.warnings else ""
    return DraftHuntingQueryOutput(
        draft_id=draft.id, name=query.name, base_version=draft.base_version,
        note="Saved as a draft. Nothing is sent to the tenant: a person opens it in the hunting query editor, reads "
             "the exact text it would send, and only saving it there lets a workflow's fixed step run it; agents "
             "can never call it." + warnings + (
                 f" It replaces version {draft.base_version} of the saved query '{query.name}' whole when saved; say "
                 "so in your reply." if draft.base_version else ""))


def register_hunting_draft_tools(registry: SavedQueryRegistry, session_factory: sessionmaker[Session],
                                 settings: Settings, clock,
                                 author_of_run: Callable[[int], str] | None = None) -> None:
    """Register both tools for agents (the assistant's). `author_of_run(run_id)` names who a run works for, as
    register_query_draft_tools takes it; the default reads `wf_runs.started_by`."""
    @registry.tool(name="list_hunting_catalog", input_model=ListHuntingCatalogInput,
                   output_model=ListHuntingCatalogOutput, for_agents=True, description=(
                       "What a hunting query may read on Defender XDR (KQL) or XSIAM (XQL): the tables or datasets, "
                       "whether each is collected here, and the columns of up to ten named ones; the document format, "
                       "the input rules, what the checks refuse in the text, and, when nothing is named, the saved "
                       "hunting queries on both platforms by name; name up to three in saved for their documents. "
                       "Reads nothing from any tenant."))
    def _list(given: ListHuntingCatalogInput, context: ToolContext) -> ListHuntingCatalogOutput:
        with session_factory() as session:
            return list_hunting_catalog(session, settings, given)

    @registry.tool(name="draft_hunting_query", input_model=DraftHuntingQueryInput,
                   output_model=DraftHuntingQueryOutput, for_agents=True, description=(
                       "Save a hunting query document as a draft for a person to review and save in the hunting "
                       "query editor. It is checked as saving would, an unknown column refused; a document with "
                       "problems is refused with every one. It sends nothing to any tenant and runs nothing."))
    def _draft(given: DraftHuntingQueryInput, context: ToolContext) -> DraftHuntingQueryOutput:
        with session_factory() as session:
            if author_of_run is not None:
                author = author_of_run(context.run_id)
            else:
                run = session.get(Run, context.run_id)
                author = run.started_by if run else "assistant"
            return draft_hunting_query(session, registry, settings, given, author, context.run_id, clock())
