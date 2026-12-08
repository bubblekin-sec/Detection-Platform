"""Saved hunting queries, and the tool each one's latest version becomes.

Immutable versions in `hunting_query_versions`, written only by `save_hunting_query` (the PUT route). The tool sends
exactly the saved text plus the row cap: no other code hands query text to a platform client, which is what keeps
"reviewed and saved by a person before anything runs it" true (assistant authoring decision 17). The tool is never
offered to agents (decision 21): a workflow's fixed step is the only caller.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.hunting.calls import CallLog, recorded
from app.hunting.cleaning import MAX_ERROR_CHARS, MAX_OUTPUT_CHARS, clean_cell, clean_name, clean_text
from app.hunting.client import HuntingClient, HuntingError, HuntingResult
from app.hunting.document import NO_INPUTS, CheckedHuntingQuery, HuntingQuery, check_hunting_query
from app.hunting.inputs import InputValueError, render_lets, template_lets
from app.hunting.kql_check import check_hunting_kql
from app.models import DataQueryVersion, HuntingQueryVersion
from workflow_engine import Invalid, Tool, ToolContext, ToolError, VersionConflict
from workflow_engine.schemas import check_schema, model_from_schema


MAX_COLUMNS = 50
# The most rows a platform answers with as rows: above 1,000 results XSIAM answers with a stream, which is never read
PLATFORM_MAX_ROWS = {"xsiam": 999}
_CAP_STAGE = {"defender": "take", "xsiam": "limit"}  # the stage that caps rows, by platform


def latest_hunting_query(session: Session, name: str) -> HuntingQueryVersion | None:
    return session.scalars(select(HuntingQueryVersion).where(HuntingQueryVersion.name == name)
                           .order_by(HuntingQueryVersion.version.desc()).limit(1)).first()


def latest_hunting_queries(session: Session) -> list[HuntingQueryVersion]:
    newest = (select(HuntingQueryVersion.name, func.max(HuntingQueryVersion.version).label("version"))
              .group_by(HuntingQueryVersion.name).subquery())
    return list(session.scalars(select(HuntingQueryVersion).join(
        newest, (newest.c.name == HuntingQueryVersion.name) & (newest.c.version == HuntingQueryVersion.version))
        .order_by(HuntingQueryVersion.name)))


def hunting_query_versions(session: Session, name: str) -> list[HuntingQueryVersion]:
    """Newest first."""
    return list(session.scalars(select(HuntingQueryVersion).where(HuntingQueryVersion.name == name)
                                .order_by(HuntingQueryVersion.version.desc())))


def check_saved_hunting_query(session: Session, document: Any, taken: set[str], settings: Settings, *,
                              assistant: bool = False) -> CheckedHuntingQuery:
    """Every check saving makes, without saving. `taken` holds the code tools' names."""
    checked = check_hunting_query(document, assistant=assistant, collected=settings.telemetry_inventory,
                                  max_lookback_hours=settings.hunting_max_lookback_hours)
    name = checked.query.name
    if name in taken:
        raise Invalid([f"name: '{name}' is the name of a tool built into the platform; choose another"])
    if session.scalar(select(DataQueryVersion.id).where(DataQueryVersion.name == name).limit(1)) is not None:
        raise Invalid([f"name: '{name}' is a saved data query; choose another"])
    return checked


def save_hunting_query(session: Session, document: Any, author: str, now: datetime, taken: set[str],
                       settings: Settings) -> tuple[HuntingQueryVersion, bool]:
    """Check and store the next version, or return the latest when the document is identical. Raises Invalid, or
    VersionConflict when someone saved the same query at the same moment."""
    stored = check_saved_hunting_query(session, document, taken, settings).query.model_dump(mode="json")
    latest = latest_hunting_query(session, stored["name"])
    if latest is not None and _as_stored(latest.document) == stored:
        return latest, False
    version = HuntingQueryVersion(name=stored["name"], version=(latest.version + 1) if latest else 1,
                                  document=stored, author=author, created_at=now)
    session.add(version)
    try:
        session.commit()
    except IntegrityError as error:
        session.rollback()
        if "uq_hunting_query_versions_name_version" not in str(error.orig):
            raise
        raise VersionConflict(f"'{stored['name']}' was saved by someone else at the same time. Save again.") from None
    return version, True


def _as_stored(document: Any) -> dict[str, Any] | None:
    """A stored document as it would be stored today, so one saved before a key was added still matches an
    identical save; None when it no longer parses."""
    try:
        return HuntingQuery.model_validate(document).model_dump(mode="json")
    except ValueError:
        return None


def platform_row_cap(platform: str, settings: Settings) -> int:
    """The most rows any query on the platform returns: HUNTING_MAX_ROWS, or less where the platform needs it."""
    return min(settings.hunting_max_rows, PLATFORM_MAX_ROWS.get(platform, settings.hunting_max_rows))


def row_limit(query: HuntingQuery, settings: Settings) -> int:
    cap = platform_row_cap(query.platform, settings)
    return min(query.limit or cap, cap)


def text_sent(query: HuntingQuery, settings: Settings, values: dict[str, Any] | None = None) -> str:
    """The input values as `let` lines (assistant authoring 7.7), the reviewed text, then the row cap on a line of its
    own (a query may end in a comment): KQL's `take`, XQL's `limit`. One row more than the limit is asked for, so the
    result can say when more matched. A query with no inputs sends exactly its text and the cap. Raises
    InputValueError when a value can't be written."""
    lets = render_lets(query.input_schema, values or {}) if query.input_schema.get("properties") else ""
    return f"{lets}{query.query.rstrip()}\n| {_CAP_STAGE[query.platform]} {row_limit(query, settings) + 1}"


def text_template(query: HuntingQuery, settings: Settings) -> str:
    """The text sent, with `<name>` where each input's value goes: what a reviewer approves. Never sent."""
    return (f"{template_lets(query.input_schema)}{query.query.rstrip()}\n"
            f"| {_CAP_STAGE[query.platform]} {row_limit(query, settings) + 1}")


class Column(BaseModel):
    name: str
    type: str


class HuntingOutput(BaseModel):
    query: str
    version: int
    platform: str
    lookback_hours: int
    columns: list[Column]
    # Columns are whatever the query projects, known only when it runs: a workflow's reference to one is not
    # checked when the workflow is saved.
    rows: list[dict[str, Any]]
    row_count: int
    truncated: bool  # more rows matched than are here
    columns_truncated: bool  # it returned more than MAX_COLUMNS columns; the rest are left out
    inputs: dict[str, Any] = {}  # the values this call was sent with (assistant authoring 7.7)
    untrusted: Literal[True] = True  # tenant data: any string in it may have been written by an attacker


def hunting_tool(version: HuntingQueryVersion, client: HuntingClient, settings: Settings,
                 calls: CallLog | None = None) -> Tool:
    """The saved version as a tool. Raises Invalid when the stored document doesn't pass today's checks and this
    process's lookback cap: a version saved under looser checks or a longer cap is not sent until saved again.
    With `calls` (a configured platform), each call is recorded and counted against HUNTING_MAX_CALLS_PER_DAY."""
    checked = check_hunting_query(version.document, max_lookback_hours=settings.hunting_max_lookback_hours)
    query, limit, number = checked.query, row_limit(checked.query, settings), version.version

    def run(given: BaseModel, context: ToolContext) -> BaseModel:
        values = given.model_dump(by_alias=True)
        try:
            sent = text_sent(query, settings, values)
        except InputValueError as error:  # nothing sent or recorded
            raise ToolError(f"{error}; nothing was sent.") from None
        if values and _reads_differently(sent, checked.tables):
            raise ToolError("The input values changed what the query reads; nothing was sent.")

        def send() -> HuntingResult:
            return client.run(sent, lookback_hours=query.lookback_hours,
                              timeout_seconds=settings.hunting_timeout_seconds)

        try:
            result = recorded(calls, send, lambda result: len(result.rows), context, platform=query.platform,
                              kind="hunting_query", query_name=query.name, query_version=number,
                              request={"inputs": values} if values else None)
        except HuntingError as error:  # may echo tenant text: cleaned and cut like any returned string
            raise ToolError(clean_text(str(error))[:MAX_ERROR_CHARS]) from None
        rows, spent = [], 0
        for row in result.rows[:limit]:
            cleaned = _row(row)
            spent += sum(len(name) + (len(value) if isinstance(value, str) else 8) for name, value in cleaned.items())
            if spent > MAX_OUTPUT_CHARS:
                break
            rows.append(cleaned)
        return HuntingOutput(
            query=query.name, version=number, platform=query.platform, lookback_hours=query.lookback_hours,
            columns=[Column(name=clean_name(str(column.get("name", ""))), type=clean_text(str(column.get("type", "")))[:50])
                     for column in result.columns[:MAX_COLUMNS]],
            rows=rows, row_count=len(rows), truncated=len(result.rows) > len(rows) or result.more,
            columns_truncated=len(result.columns) > MAX_COLUMNS
            or any(len(row) > MAX_COLUMNS for row in result.rows[:len(rows)]), inputs=values)

    return Tool(name=query.name, description=query.description,
                input_model=model_from_schema(query.input_schema, f"{query.name}_input"), output_model=HuntingOutput,
                run=run, for_agents=False)


def _reads_differently(sent: str, tables: list[str]) -> bool:
    """Whether the text with its values written in is refused by the checks or reads other tables than the reviewed
    text. Defence in depth: the literals are the boundary (app/hunting/inputs.py)."""
    checked = check_hunting_kql(sent)
    return bool(checked.errors) or checked.tables != tables


def refused_hunting_tool(version: HuntingQueryVersion, reason: str) -> Tool:
    """A version today's checks or this process's lookback cap refuse, as a tool that says so when a step calls it
    (rather than vanishing, which a workflow would report as an unknown tool). It never reaches a client."""
    document = version.document if isinstance(version.document, dict) else {}
    description = clean_text(str(document.get("description") or ""))[:2000] or "A saved hunting query."

    def run(given: BaseModel, context: ToolContext) -> BaseModel:
        raise ToolError(f"Hunting query '{version.name}' v{version.version} is refused by today's checks, so it is not "
                        f"sent: {clean_text(reason)[:MAX_ERROR_CHARS]}. Review it and save it again.")

    schema = document.get("input_schema", NO_INPUTS)
    # Its stored inputs where they still make a model, so a step passing them reaches the reason, not "extra fields"
    input_model = (model_from_schema(schema, f"{version.name}_input") if not check_schema(schema, "input_schema")
                   else _AnyInput)
    return Tool(name=version.name, description=description, input_model=input_model, output_model=HuntingOutput,
                run=run, for_agents=False)


class _AnyInput(BaseModel):
    model_config = ConfigDict(extra="allow")


def _row(row: dict[str, Any]) -> dict[str, Any]:
    """The first MAX_COLUMNS columns, cleaned. Names that become equal once cleaned stay apart."""
    cleaned: dict[str, Any] = {}
    for name, value in list(row.items())[:MAX_COLUMNS]:
        name = clean_name(str(name))
        while name in cleaned:
            name += "_"
        cleaned[name] = clean_cell(value)
    return cleaned
