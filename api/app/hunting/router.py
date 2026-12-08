"""HTTP routes for saved hunting queries (app/hunting/saved.py). Saving one makes it a tool for workflow steps at
once. These routes check, store and explain; none of them sends a query to a platform."""

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_session
from app.hunting.document import NO_INPUTS
from app.hunting.explain import HuntingExplanation, explain_hunting_query
from app.hunting.saved import (
    check_saved_hunting_query, hunting_query_versions, latest_hunting_queries, latest_hunting_query,
    save_hunting_query,
)
from app.models import HuntingQueryVersion
from app.workflows import LOCAL_IDENTITY
from app.workflows.query_explain import Callers
from app.workflows.router import tool_callers
from workflow_engine import Invalid, VersionConflict

router = APIRouter(tags=["hunting queries"])
SessionDep = Annotated[Session, Depends(get_session)]


class HuntingQuerySummary(BaseModel):
    name: str
    hidden_by_built_in_tool: bool  # a built-in tool took the name after it was saved: workflows get that tool
    description: str
    platform: str
    latest_version: int
    author: str
    updated_at: datetime


class HuntingQueryVersionOut(BaseModel):
    name: str
    hidden_by_built_in_tool: bool
    version: int
    author: str
    created_at: datetime
    document: dict[str, Any]


class HuntingQueryVersionSummary(BaseModel):
    version: int
    author: str
    created_at: datetime


class HuntingQueryCheck(BaseModel):
    errors: list[str]  # always empty: a document with problems gets the 422 saving would give
    explanation: HuntingExplanation


def _built_in(request: Request) -> set[str]:
    return request.app.state.workflow_registry.code_tool_names()


def _out(version: HuntingQueryVersion, built_in: set[str]) -> HuntingQueryVersionOut:
    return HuntingQueryVersionOut(name=version.name, hidden_by_built_in_tool=version.name in built_in,
                                  version=version.version, author=version.author, created_at=version.created_at,
                                  document=version.document)


def _not_found(name: str) -> HTTPException:
    return HTTPException(status_code=404, detail={"errors": [f"Hunting query '{name}' not found."]})


def _named(name: str, document: dict[str, Any]) -> dict[str, Any]:
    """The document under the URL's name; a different name in it is the 422 saving and checking both give."""
    if document.get("name", name) != name:
        raise HTTPException(status_code=422, detail={"errors": [f"name: must be '{name}', as in the URL"]})
    return {**document, "name": name}


@router.get("/api/hunting-queries")
def list_hunting_queries(request: Request, session: SessionDep) -> list[HuntingQuerySummary]:
    """Every saved hunting query, from its latest version."""
    built_in = _built_in(request)
    return [HuntingQuerySummary(name=item.name, hidden_by_built_in_tool=item.name in built_in,
                                description=item.document["description"], platform=item.document["platform"],
                                latest_version=item.version, author=item.author, updated_at=item.created_at)
            for item in latest_hunting_queries(session)]


@router.get("/api/hunting-queries/{name}")
def get_hunting_query(name: str, request: Request, session: SessionDep) -> HuntingQueryVersionOut:
    version = latest_hunting_query(session, name)
    if version is None:
        raise _not_found(name)
    return _out(version, _built_in(request))


@router.get("/api/hunting-queries/{name}/versions")
def list_hunting_query_versions(name: str, session: SessionDep) -> list[HuntingQueryVersionSummary]:
    """Newest first."""
    versions = hunting_query_versions(session, name)
    if not versions:
        raise _not_found(name)
    return [HuntingQueryVersionSummary(version=item.version, author=item.author, created_at=item.created_at)
            for item in versions]


@router.get("/api/hunting-queries/{name}/versions/{version}")
def get_hunting_query_version(name: str, version: int, request: Request,
                              session: SessionDep) -> HuntingQueryVersionOut:
    versions = hunting_query_versions(session, name)
    if not versions:
        raise _not_found(name)
    for item in versions:
        if item.version == version:
            return _out(item, _built_in(request))
    raise HTTPException(status_code=404, detail={"errors": [
        f"Hunting query '{name}' has no version {version}; the latest is version {versions[0].version}."]})


@router.post("/api/hunting-queries/{name}/validate",
             responses={422: {"description": "The problems saving would report."}})
def check_hunting_query_version(name: str, document: Annotated[dict[str, Any], Body()], request: Request,
                                session: SessionDep) -> HuntingQueryCheck:
    """Check the document exactly as saving it would, without saving or sending anything, and say what saving
    approves: the text the platform would receive, what it reads, its bounds, and who calls it."""
    settings = request.app.state.settings
    try:
        checked = check_saved_hunting_query(session, _named(name, document), _built_in(request), settings)
    except Invalid as invalid:
        raise HTTPException(status_code=422, detail={"errors": invalid.errors}) from None
    latest = latest_hunting_query(session, name)
    workflows, skills = tool_callers(session, name)
    return HuntingQueryCheck(errors=[], explanation=explain_hunting_query(
        checked, settings, latest_version=latest.version if latest else None,
        used_by=Callers(workflows=workflows, skills=skills),
        latest_input_schema=latest.document.get("input_schema", NO_INPUTS)
        if latest and isinstance(latest.document, dict) else None))


@router.put("/api/hunting-queries/{name}", status_code=201,
            responses={200: {"description": "Identical to the latest version: nothing saved."}})
def save_hunting_query_version(name: str, document: Annotated[dict[str, Any], Body()], request: Request,
                               response: Response, session: SessionDep) -> HuntingQueryVersionOut:
    """Check and save the document as the query's next version: the approval that lets a workflow step run this
    text against the platform. Workflows that call it get this version from their next step that runs it."""
    try:
        version, created = save_hunting_query(session, _named(name, document), LOCAL_IDENTITY, datetime.now(UTC),
                                              _built_in(request), request.app.state.settings)
    except Invalid as invalid:
        raise HTTPException(status_code=422, detail={"errors": invalid.errors}) from None
    except VersionConflict as conflict:
        raise HTTPException(status_code=409, detail={"errors": [str(conflict)]}) from None
    if not created:
        response.status_code = 200
    return _out(version, set())
