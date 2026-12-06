"""Saved hunting queries, and the tool each one's latest version becomes.

Immutable versions in `hunting_query_versions`, written only by `save_hunting_query` (the PUT route). The tool sends
exactly the saved text plus the row cap: no other code hands query text to a platform client, which is what keeps
"reviewed and saved by a person before anything runs it" true (assistant authoring decision 17). The tool is never
offered to agents (decision 21): a workflow's fixed step is the only caller.
"""

import json
import logging
import math
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.hunting.calls import CallLog
from app.hunting.client import HuntingClient, HuntingError, HuntingResult
from app.hunting.document import NO_INPUTS, CheckedHuntingQuery, HuntingQuery, check_hunting_query
from app.models import DataQueryVersion, HuntingQueryVersion
from app.text import without_invisible
from workflow_engine import Invalid, Tool, ToolContext, ToolError, VersionConflict
from workflow_engine.schemas import model_from_schema

log = logging.getLogger(__name__)

MAX_CELL_CHARS = 2000
MAX_COLUMNS = 50
MAX_OUTPUT_CHARS = 1_000_000  # of names and text across all rows: the output is stored whole and shown to later steps
MAX_ERROR_CHARS = 500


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


def row_limit(query: HuntingQuery, settings: Settings) -> int:
    return min(query.limit or settings.hunting_max_rows, settings.hunting_max_rows)


def text_sent(query: HuntingQuery, settings: Settings) -> str:
    """The reviewed text, then the row cap on a line of its own (a query may end in a comment). One row more than
    the limit is asked for, so the result can say when more matched."""
    return f"{query.query.rstrip()}\n| take {row_limit(query, settings) + 1}"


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
    untrusted: Literal[True] = True  # tenant data: any string in it may have been written by an attacker


def hunting_tool(version: HuntingQueryVersion, client: HuntingClient, settings: Settings,
                 calls: CallLog | None = None) -> Tool:
    """The saved version as a tool. Raises Invalid when the stored document doesn't pass today's checks and this
    process's lookback cap: a version saved under looser checks or a longer cap is not sent until saved again.
    With `calls` (a configured platform), each call is recorded and counted against HUNTING_MAX_CALLS_PER_DAY."""
    query = check_hunting_query(version.document, max_lookback_hours=settings.hunting_max_lookback_hours).query
    limit, sent, number = row_limit(query, settings), text_sent(query, settings), version.version

    def send(context: ToolContext) -> HuntingResult:
        if calls is None:
            return client.run(sent, lookback_hours=query.lookback_hours, timeout_seconds=settings.hunting_timeout_seconds)
        call = calls.start(platform=query.platform, query_name=query.name, query_version=number,
                           run_id=context.run_id, step_id=context.step_id)
        try:
            result = client.run(sent, lookback_hours=query.lookback_hours,
                                timeout_seconds=settings.hunting_timeout_seconds)
        except HuntingError as error:
            _finish(calls, call, error=_text(str(error)), sent=error.sent)
            raise
        except Exception as error:
            _finish(calls, call, error=f"internal error ({type(error).__name__})")
            raise
        _finish(calls, call, row_count=len(result.rows))
        return result

    def run(given: BaseModel, context: ToolContext) -> BaseModel:
        try:
            result = send(context)
        except HuntingError as error:  # may echo tenant text: cleaned and cut like any returned string
            raise ToolError(_text(str(error))[:MAX_ERROR_CHARS]) from None
        rows, spent = [], 0
        for row in result.rows[:limit]:
            cleaned = _row(row)
            spent += sum(len(name) + (len(value) if isinstance(value, str) else 8) for name, value in cleaned.items())
            if spent > MAX_OUTPUT_CHARS:
                break
            rows.append(cleaned)
        return HuntingOutput(
            query=query.name, version=number, platform=query.platform, lookback_hours=query.lookback_hours,
            columns=[Column(name=_name(str(column.get("name", ""))), type=_text(str(column.get("type", "")))[:50])
                     for column in result.columns[:MAX_COLUMNS]],
            rows=rows, row_count=len(rows), truncated=len(result.rows) > len(rows),
            columns_truncated=len(result.columns) > MAX_COLUMNS
            or any(len(row) > MAX_COLUMNS for row in result.rows[:len(rows)]))

    return Tool(name=query.name, description=query.description,
                input_model=model_from_schema(NO_INPUTS, f"{query.name}_input"), output_model=HuntingOutput,
                run=run, for_agents=False)


def _finish(calls: CallLog, call: int, **outcome: Any) -> None:
    """Record how a call ended. If that fails, the row stays `running` (still counted) and the step keeps the
    platform's answer or error: losing the record must not lose the result, or make a re-run send the query again."""
    try:
        calls.finish(call, **outcome)
    except Exception:
        log.exception("Could not record how hunting call %s ended; it stays 'running'", call)


def refused_hunting_tool(version: HuntingQueryVersion, reason: str) -> Tool:
    """A version today's checks or this process's lookback cap refuse, as a tool that says so when a step calls it
    (rather than vanishing, which a workflow would report as an unknown tool). It never reaches a client."""
    document = version.document if isinstance(version.document, dict) else {}
    description = _text(str(document.get("description") or ""))[:2000] or "A saved hunting query."

    def run(given: BaseModel, context: ToolContext) -> BaseModel:
        raise ToolError(f"Hunting query '{version.name}' v{version.version} is refused by today's checks, so it is not "
                        f"sent: {_text(reason)[:MAX_ERROR_CHARS]}. Review it and save it again.")

    return Tool(name=version.name, description=description,
                input_model=model_from_schema(NO_INPUTS, f"{version.name}_input"), output_model=HuntingOutput,
                run=run, for_agents=False)


def _row(row: dict[str, Any]) -> dict[str, Any]:
    """The first MAX_COLUMNS columns, cleaned. Names that become equal once cleaned stay apart."""
    cleaned: dict[str, Any] = {}
    for name, value in list(row.items())[:MAX_COLUMNS]:
        name = _name(str(name))
        while name in cleaned:
            name += "_"
        cleaned[name] = _cell(value)
    return cleaned


def _name(value: str) -> str:
    return _text(value)[:200] or "column"


def _cell(value: Any) -> Any:
    """A returned value made safe to store and to show a model: text without control or invisible characters, cut
    to MAX_CELL_CHARS; anything nested as its JSON text, cut the same way; a number JSON can't hold as nothing."""
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict | list | tuple):
        value = json.dumps(value, default=str, ensure_ascii=False)
    text = _text(str(value))
    return text if len(text) <= MAX_CELL_CHARS else text[: MAX_CELL_CHARS - 1] + "…"


def _text(value: str) -> str:
    return without_invisible(value)
