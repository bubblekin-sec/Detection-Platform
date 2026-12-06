"""Saved data queries, and the registry that serves each one's latest version as a tool.

A data query (app/workflows/data_queries.py) is saved as immutable versions in `data_query_versions`. The API and the
worker each build their tool registry once at start-up; `SavedQueryRegistry` looks saved queries up in the database on
every `get` and iteration, so a query saved through one process is a tool in the other without a restart. The engine
reads a registry only through `get` and iteration (workflow_engine/PORTING.md), so it needs no change for this.

Saved hunting queries (app/hunting/saved.py) are served the same way, after the data queries. The three kinds share
one namespace: code tools win a name clash, then data queries, and saving refuses a name another kind holds.

Runs do not pin a query's
version (assistant authoring decision 15): a step uses the latest version when it runs, and its output records which.
"""

import logging
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, create_model
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.hunting.calls import CallLog
from app.hunting.client import DisabledHuntingClient, HuntingClient
from app.hunting.saved import hunting_tool, latest_hunting_queries, latest_hunting_query, refused_hunting_tool
from app.models import DataQueryVersion, HuntingQueryVersion
from app.profiles.seed import latest_version
from app.workflows.data_queries import DataQuery, column_types, run_data_query, validate_data_query
from workflow_engine import Invalid, Tool, ToolContext, ToolRegistry, VersionConflict
from workflow_engine.schemas import model_from_schema

log = logging.getLogger(__name__)
_PYTHON_TYPES: dict[str, Any] = {"integer": int, "number": int | float, "string": str, "boolean": bool,
                                 "datetime": str}  # date-times arrive as ISO 8601 text


def latest_query(session: Session, name: str) -> DataQueryVersion | None:
    return session.scalars(select(DataQueryVersion).where(DataQueryVersion.name == name)
                           .order_by(DataQueryVersion.version.desc()).limit(1)).first()


def latest_queries(session: Session) -> list[DataQueryVersion]:
    newest = (select(DataQueryVersion.name, func.max(DataQueryVersion.version).label("version"))
              .group_by(DataQueryVersion.name).subquery())
    return list(session.scalars(select(DataQueryVersion).join(
        newest, (newest.c.name == DataQueryVersion.name) & (newest.c.version == DataQueryVersion.version))
        .order_by(DataQueryVersion.name)))


def query_versions(session: Session, name: str) -> list[DataQueryVersion]:
    """Newest first, as the library lists skill and workflow versions."""
    return list(session.scalars(select(DataQueryVersion).where(DataQueryVersion.name == name)
                                .order_by(DataQueryVersion.version.desc())))


def check_data_query(session: Session, document: Any, taken: set[str]) -> DataQuery:
    """Every check saving makes, without saving: the parsed query, or Invalid. `taken` holds the code tools' names."""
    query = validate_data_query(document)
    if query.name in taken:
        raise Invalid([f"name: '{query.name}' is the name of a tool built into the platform; choose another"])
    if latest_hunting_query(session, query.name) is not None:
        raise Invalid([f"name: '{query.name}' is a saved hunting query; choose another"])
    if query.profile is not None and latest_version(session, query.profile) is None:  # else it fails on every run
        raise Invalid([f"profile: no profile '{query.profile}'"])
    try:  # as validate_skill does: a schema that passes the checks but still can't become a model
        output_model(query)
    except Exception as error:
        raise Invalid([f"select: the result could not be turned into a model ({type(error).__name__})"]) from None
    return query


def save_data_query(session: Session, document: Any, author: str, now: datetime,
                    taken: set[str]) -> tuple[DataQueryVersion, bool]:
    """Validate and store the next version, or return the latest when the document is identical. `taken` holds the
    code tools' names. Raises Invalid, or VersionConflict when someone saved the same query at the same moment."""
    query = check_data_query(session, document, taken)
    stored = query.model_dump(mode="json")
    latest = latest_query(session, query.name)
    # compared as parsed, so an older document without a key added since (such as profile) still matches
    if latest is not None and validate_data_query(latest.document).model_dump(mode="json") == stored:
        return latest, False
    version = DataQueryVersion(name=query.name, version=(latest.version + 1) if latest else 1, document=stored,
                               author=author, created_at=now)
    session.add(version)
    try:
        session.commit()
    except IntegrityError as error:
        session.rollback()
        if "uq_data_query_versions_name_version" not in str(error.orig):
            raise
        raise VersionConflict(f"'{query.name}' was saved by someone else at the same time. Save again.") from None
    return version, True


def output_model(query: DataQuery) -> type[BaseModel]:
    """The tool's output: the rows typed column by column, so a workflow's references to them are checked on save."""
    row = create_model(f"{query.name}_row", __config__=ConfigDict(extra="forbid"),
                       **{name: ((_PYTHON_TYPES[kind] | None, None) if nullable else (_PYTHON_TYPES[kind], ...))
                          for name, (kind, nullable) in column_types(query).items()})
    extra = {"profile": (ProfileUsed, ...)} if query.profile else {}
    return create_model(f"{query.name}_output", __config__=ConfigDict(extra="forbid"), query=(str, ...),
                        version=(int, ...), rows=(list[row], ...), row_count=(int, ...), truncated=(bool, ...),
                        **extra)


class ProfileUsed(BaseModel):
    """The profile version a query's profile-relative fields were read under when it ran."""
    slug: str
    version: int
    priority_threshold: float | None


class SavedQueryRegistry(ToolRegistry):
    """Code tools, then the latest version of each saved data query, then of each saved hunting query.

    `hunting` holds the platform clients, by platform. Only the worker passes any: everywhere else a hunting tool
    is listed and validated against, and fails if run, so the API can never send a query."""

    def __init__(self, session_factory: sessionmaker[Session], settings: Settings,
                 hunting: Mapping[str, HuntingClient] | None = None):
        super().__init__()
        self._session_factory = session_factory
        self._settings = settings
        self._hunting = dict(hunting or {})
        self._calls = CallLog(session_factory, settings)  # used only with a configured platform's client
        self._built: dict[tuple, Tool | None] = {}  # by table and version: versions never change

    def code_tool_names(self) -> set[str]:
        return {tool.name for tool in super().__iter__()}

    def get(self, name: str) -> Tool | None:
        tool = super().get(name)
        if tool is not None:
            return tool
        with self._session_factory() as session:
            version = latest_query(session, name) or latest_hunting_query(session, name)
        return self._tool(version) if version is not None else None

    def __iter__(self):
        tools = {tool.name: tool for tool in super().__iter__()}
        with self._session_factory() as session:
            saved = [*latest_queries(session), *latest_hunting_queries(session)]
        for version in saved:
            if version.name in tools:  # a code tool took the name after it was saved, or two saves raced
                log.warning("Saved query %s (%s) is hidden by another tool of the same name", version.name,
                            version.__tablename__)
            elif (tool := self._tool(version)) is not None:
                tools[version.name] = tool
        return iter(sorted(tools.values(), key=lambda tool: tool.name))

    def _tool(self, version: DataQueryVersion | HuntingQueryVersion) -> Tool | None:
        key = (version.__tablename__, version.id, version.name, version.version)
        if key not in self._built:
            self._built[key] = (self._build_hunting if isinstance(version, HuntingQueryVersion) else self._build)(version)
        return self._built[key]

    def _build_hunting(self, version: HuntingQueryVersion) -> Tool:
        platform = version.document.get("platform", "") if isinstance(version.document, dict) else ""
        try:
            client = self._hunting.get(platform)
            if client is None:  # nothing is sent, so nothing is recorded or counted
                return hunting_tool(version, DisabledHuntingClient(platform), self._settings)
            return hunting_tool(version, client, self._settings, self._calls)
        except Exception as error:  # the checks or the lookback cap tightened under it: not sent until saved again
            log.warning("Saved hunting query %s v%s is refused by today's checks: %s", version.name, version.version,
                        error)
            return refused_hunting_tool(version, "; ".join(error.errors) if isinstance(error, Invalid) else str(error))

    def _build(self, version: DataQueryVersion) -> Tool | None:
        try:
            query = validate_data_query(version.document)
            outputs, inputs = output_model(query), model_from_schema(query.input_schema, f"{query.name}_input")
        except Exception as error:  # a dataset changed under it: unavailable until saved again, never fatal to a listing
            log.warning("Saved data query %s v%s can't be served: %s", version.name, version.version, error)
            return None
        session_factory, settings, number = self._session_factory, self._settings, version.version

        def run(given: BaseModel, context: ToolContext) -> BaseModel:
            with session_factory() as session:
                result = run_data_query(session, query, given.model_dump(by_alias=True), settings)
            return outputs.model_validate({**result, "version": number})

        return Tool(name=query.name, description=query.description,
                    input_model=inputs, output_model=outputs,
                    run=run, for_agents=True)
