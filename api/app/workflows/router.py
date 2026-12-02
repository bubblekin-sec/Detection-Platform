"""HTTP routes for workflow definitions and runs. Validation, storage and execution belong to workflow_engine."""

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_session
from app.workflows import LOCAL_IDENTITY, caps, runner_alive
from workflow_engine import Invalid, VersionConflict, WorkflowDefinition, validate_run_input, validate_workflow
from workflow_engine.generate import json_schema
from workflow_engine.store import (
    FINISHED, Definition, DefinitionVersion, Run, latest_version, queue_run, request_cancel, save_workflow, step_results,
)

router = APIRouter(tags=["workflows"])
SessionDep = Annotated[Session, Depends(get_session)]


class WorkflowSummary(BaseModel):
    slug: str
    name: str
    latest_version: int
    updated_at: datetime


class WorkflowVersionOut(BaseModel):
    slug: str
    name: str
    version: int
    author: str
    created_at: datetime
    document: dict[str, Any]


class RunCreate(BaseModel):
    input: dict[str, Any] = Field(default_factory=dict)


class StepOut(BaseModel):
    step_id: str
    item_key: str
    status: str
    output: Any
    error: str | None
    tokens_used: int
    started_at: datetime
    finished_at: datetime | None


class WorkflowRunOut(BaseModel):
    id: int
    workflow: str
    workflow_version: int
    status: str
    input: dict[str, Any]
    started_by: str
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    current_step: str | None
    tokens_used: int
    token_budget: int
    cancel_requested: bool
    error: str | None
    steps: list[StepOut]


def _invalid(errors: list[str]) -> HTTPException:
    return HTTPException(status_code=422, detail={"errors": errors})


def _not_found(what: str) -> HTTPException:
    return HTTPException(status_code=404, detail={"errors": [f"{what} not found."]})


def _version_out(session: Session, version: DefinitionVersion) -> WorkflowVersionOut:
    definition = session.get(Definition, version.definition_id)
    return WorkflowVersionOut(slug=definition.slug, name=version.document["name"], version=version.version,
                              author=version.author, created_at=version.created_at, document=version.document)


def _run_out(session: Session, run: Run) -> WorkflowRunOut:
    version = session.get(DefinitionVersion, run.workflow_version_id)
    definition = session.get(Definition, version.definition_id)
    steps = [StepOut.model_validate(step, from_attributes=True) for step in step_results(session, run.id)]
    return WorkflowRunOut(
        id=run.id, workflow=definition.slug, workflow_version=version.version, status=run.status, input=run.input,
        started_by=run.started_by, queued_at=run.queued_at, started_at=run.started_at, finished_at=run.finished_at,
        current_step=run.current_step, tokens_used=run.tokens_used, token_budget=run.token_budget,
        cancel_requested=run.cancel_requested, error=run.error, steps=steps,
    )


@router.get("/api/workflow-schema")
def definition_schema() -> Response:
    """The JSON Schema of a workflow document (format version 1), as published in workflow_engine/schema/."""
    return Response(content=json_schema(), media_type="application/schema+json")


@router.get("/api/workflows")
def list_workflows(session: SessionDep) -> list[WorkflowSummary]:
    latest = (
        select(DefinitionVersion.definition_id, func.max(DefinitionVersion.version).label("version"))
        .group_by(DefinitionVersion.definition_id).subquery()
    )
    rows = session.execute(
        select(Definition.slug, Definition.name, DefinitionVersion.version, DefinitionVersion.created_at)
        .join(latest, latest.c.definition_id == Definition.id)
        .join(DefinitionVersion, (DefinitionVersion.definition_id == Definition.id) & (DefinitionVersion.version == latest.c.version))
        .where(Definition.kind == "workflow").order_by(Definition.slug)
    ).all()
    return [WorkflowSummary(slug=slug, name=name, latest_version=version, updated_at=at) for slug, name, version, at in rows]


@router.get("/api/workflows/{slug}")
def get_workflow(slug: str, session: SessionDep) -> WorkflowVersionOut:
    version = latest_version(session, "workflow", slug)
    if version is None:
        raise _not_found(f"Workflow '{slug}'")
    return _version_out(session, version)


@router.put("/api/workflows/{slug}", status_code=201,
            responses={200: {"description": "Identical to the latest version: nothing saved."}})
def save_workflow_version(
    slug: str, document: Annotated[dict[str, Any], Body()], request: Request, response: Response, session: SessionDep,
) -> WorkflowVersionOut:
    """Validate and save the document as the workflow's next version. Earlier versions are never changed."""
    if document.get("slug", slug) != slug:
        raise _invalid([f"slug: must be '{slug}', as in the URL"])
    try:
        definition = validate_workflow({**document, "slug": slug}, request.app.state.workflow_registry,
                                       caps(request.app.state.settings))
        version, created = save_workflow(session, definition, LOCAL_IDENTITY, datetime.now(UTC))
    except Invalid as invalid:
        raise _invalid(invalid.errors) from None
    except VersionConflict as conflict:
        raise HTTPException(status_code=409, detail={"errors": [str(conflict)]}) from None
    if not created:
        response.status_code = 200
    return _version_out(session, version)


@router.post("/api/workflows/{slug}/runs", status_code=202)
def start_run(slug: str, request: Request, session: SessionDep, body: RunCreate | None = None) -> WorkflowRunOut:
    """Queue a run of the latest version. A worker executes it; poll GET /api/workflow-runs/{id}."""
    version = latest_version(session, "workflow", slug)
    if version is None:
        raise _not_found(f"Workflow '{slug}'")
    definition = WorkflowDefinition.model_validate(version.document)
    try:
        run_input = validate_run_input(definition, (body or RunCreate()).input)
    except Invalid as invalid:
        raise _invalid(invalid.errors) from None
    # The platform maximum may have been lowered since this version was saved.
    budget = min(definition.limits.token_budget, request.app.state.settings.workflow_max_token_budget)
    run = queue_run(session, version, run_input, started_by=LOCAL_IDENTITY, token_budget=budget, now=datetime.now(UTC))
    return _run_out(session, run)


@router.get("/api/workflow-runs/{run_id}")
def get_run(run_id: int, session: SessionDep) -> WorkflowRunOut:
    run = session.get(Run, run_id)
    if run is None:
        raise _not_found(f"Workflow run {run_id}")
    return _run_out(session, run)


@router.post("/api/workflow-runs/{run_id}/cancel", responses={409: {"description": "The run already finished."}})
def cancel_run(run_id: int, request: Request, session: SessionDep) -> WorkflowRunOut:
    """Cancel a queued run, or a running one whose worker stopped, at once. Ask any other running run to stop before
    its next step (`cancel_requested`); a request during its last step is too late, and it ends `succeeded`."""
    run = session.get(Run, run_id)
    if run is None:
        raise _not_found(f"Workflow run {run_id}")
    was = run.status
    if was not in FINISHED:
        run = request_cancel(session, run_id, datetime.now(UTC), runner_alive(request.app.state.session_factory))
    if was in FINISHED or (run.status in FINISHED and run.status != "cancelled"):  # it may finish meanwhile
        raise HTTPException(status_code=409, detail={"errors": [f"Workflow run {run_id} already finished ({run.status})."]})
    return _run_out(session, run)
