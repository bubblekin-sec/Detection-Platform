"""HTTP routes for saved data queries (app/workflows/saved_queries.py). Saving one makes it a tool at once."""

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import DataQueryVersion
from app.workflows import LOCAL_IDENTITY
from app.profiles.seed import latest_version
from app.workflows.data_queries import priority_threshold
from app.workflows.query_explain import Callers, Explanation, ProfileOut, explain
from app.workflows.router import tool_callers
from app.workflows.saved_queries import (
    check_data_query, latest_queries, latest_query, query_versions, save_data_query,
)
from workflow_engine import Invalid, VersionConflict

router = APIRouter(tags=["data queries"])
SessionDep = Annotated[Session, Depends(get_session)]


class DataQuerySummary(BaseModel):
    name: str
    hidden_by_built_in_tool: bool  # a built-in tool took the name after it was saved: workflows get that tool
    description: str
    dataset: str
    latest_version: int
    author: str
    updated_at: datetime


class DataQueryVersionOut(BaseModel):
    name: str
    hidden_by_built_in_tool: bool
    version: int
    author: str
    created_at: datetime
    document: dict[str, Any]


class DataQueryVersionSummary(BaseModel):
    version: int
    author: str
    created_at: datetime


def _built_in(request: Request) -> set[str]:
    return request.app.state.workflow_registry.code_tool_names()


def _out(version: DataQueryVersion, built_in: set[str]) -> DataQueryVersionOut:
    return DataQueryVersionOut(name=version.name, hidden_by_built_in_tool=version.name in built_in,
                               version=version.version, author=version.author, created_at=version.created_at,
                               document=version.document)


def _not_found(name: str) -> HTTPException:
    return HTTPException(status_code=404, detail={"errors": [f"Data query '{name}' not found."]})


@router.get("/api/data-queries")
def list_data_queries(request: Request, session: SessionDep) -> list[DataQuerySummary]:
    """Every saved data query, from its latest version."""
    built_in = _built_in(request)
    return [DataQuerySummary(name=item.name, hidden_by_built_in_tool=item.name in built_in, description=item.document["description"],
                             dataset=item.document["dataset"], latest_version=item.version, author=item.author,
                             updated_at=item.created_at) for item in latest_queries(session)]


@router.get("/api/data-queries/{name}")
def get_data_query(name: str, request: Request, session: SessionDep) -> DataQueryVersionOut:
    version = latest_query(session, name)
    if version is None:
        raise _not_found(name)
    return _out(version, _built_in(request))


@router.get("/api/data-queries/{name}/versions")
def list_data_query_versions(name: str, session: SessionDep) -> list[DataQueryVersionSummary]:
    """Newest first."""
    versions = query_versions(session, name)
    if not versions:
        raise _not_found(name)
    return [DataQueryVersionSummary(version=item.version, author=item.author, created_at=item.created_at)
            for item in versions]


@router.get("/api/data-queries/{name}/versions/{version}")
def get_data_query_version(name: str, version: int, request: Request, session: SessionDep) -> DataQueryVersionOut:
    versions = query_versions(session, name)
    if not versions:
        raise _not_found(name)
    for item in versions:
        if item.version == version:
            return _out(item, _built_in(request))
    raise HTTPException(status_code=404, detail={"errors": [
        f"Data query '{name}' has no version {version}; the latest is version {versions[0].version}."]})


class DataQueryCheck(BaseModel):
    errors: list[str]  # always empty: a document with problems gets the 422 saving would give
    explanation: Explanation


@router.post("/api/data-queries/{name}/validate",
             responses={422: {"description": "The problems saving would report."}})
def check_data_query_version(name: str, document: Annotated[dict[str, Any], Body()], request: Request,
                             session: SessionDep) -> DataQueryCheck:
    """Check the document exactly as saving it would, without saving, and explain in words what it reads, returns
    and may do, and who calls it: what saving approves. The editor shows it beside the JSON."""
    query = _checked(name, document, request, session)
    profile = None
    if query.profile is not None:
        version = latest_version(session, query.profile)  # exists: checked
        profile = ProfileOut(slug=query.profile, version=version.version,
                             priority_threshold=priority_threshold(version.definition))
    latest = latest_query(session, name)
    workflows, skills = tool_callers(session, name)
    return DataQueryCheck(errors=[], explanation=explain(
        query, request.app.state.settings, profile=profile, latest_version=latest.version if latest else None,
        used_by=Callers(workflows=workflows, skills=skills)))


def _named(name: str, document: dict[str, Any]) -> dict[str, Any]:
    """The document under the URL's name; a different name in it is the 422 saving and checking both give."""
    if document.get("name", name) != name:
        raise HTTPException(status_code=422, detail={"errors": [f"name: must be '{name}', as in the URL"]})
    return {**document, "name": name}


def _checked(name: str, document: dict[str, Any], request: Request, session: Session):
    document = _named(name, document)
    try:
        return check_data_query(session, document, _built_in(request))
    except Invalid as invalid:
        raise HTTPException(status_code=422, detail={"errors": invalid.errors}) from None


@router.put("/api/data-queries/{name}", status_code=201,
            responses={200: {"description": "Identical to the latest version: nothing saved."}})
def save_data_query_version(name: str, document: Annotated[dict[str, Any], Body()], request: Request,
                            response: Response, session: SessionDep) -> DataQueryVersionOut:
    """Validate and save the document as the query's next version. Workflows that call it get this version from
    their next step that runs it. A name used by a tool built into the platform is refused."""
    try:
        version, created = save_data_query(session, _named(name, document), LOCAL_IDENTITY, datetime.now(UTC),
                                           _built_in(request))
    except Invalid as invalid:
        raise HTTPException(status_code=422, detail={"errors": invalid.errors}) from None
    except VersionConflict as conflict:
        raise HTTPException(status_code=409, detail={"errors": [str(conflict)]}) from None
    if not created:
        response.status_code = 200
    return _out(version, set())
