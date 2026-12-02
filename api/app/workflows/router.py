"""HTTP routes for workflow and skill definitions and for runs. Validation, storage and execution belong to
workflow_engine."""

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_session
from app.workflows import LOCAL_IDENTITY, caps, runner_alive
from workflow_engine import (
    Invalid, VersionConflict, WorkflowDefinition, validate_run_input, validate_skill, validate_workflow,
)
from workflow_engine.generate import json_schema
from workflow_engine.store import (
    FINISHED, Definition, DefinitionVersion, Run, SkillMissing, latest_skill, latest_version, queue_run,
    request_cancel, save_skill, save_workflow, step_results,
)

router = APIRouter(tags=["workflows"])
SessionDep = Annotated[Session, Depends(get_session)]
Document = Annotated[dict[str, Any], Body()]


class DefinitionSummary(BaseModel):
    slug: str
    name: str
    latest_version: int
    updated_at: datetime


class DefinitionVersionOut(BaseModel):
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
    model: str | None
    started_at: datetime
    finished_at: datetime | None


class WorkflowRunOut(BaseModel):
    id: int
    workflow: str
    workflow_version: int
    skill_versions: dict[str, int]  # skill slug -> the version this run uses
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


def _version_out(session: Session, version: DefinitionVersion) -> DefinitionVersionOut:
    definition = session.get(Definition, version.definition_id)
    return DefinitionVersionOut(slug=definition.slug, name=version.document["name"], version=version.version,
                                author=version.author, created_at=version.created_at, document=version.document)


def _run_out(session: Session, run: Run) -> WorkflowRunOut:
    version = session.get(DefinitionVersion, run.workflow_version_id)
    definition = session.get(Definition, version.definition_id)
    steps = [StepOut.model_validate(step, from_attributes=True) for step in step_results(session, run.id)]
    skill_versions = {slug: session.get(DefinitionVersion, version_id).version
                      for slug, version_id in (run.skill_versions or {}).items()}
    return WorkflowRunOut(
        id=run.id, workflow=definition.slug, workflow_version=version.version, skill_versions=skill_versions,
        status=run.status, input=run.input, started_by=run.started_by, queued_at=run.queued_at,
        started_at=run.started_at, finished_at=run.finished_at, current_step=run.current_step,
        tokens_used=run.tokens_used, token_budget=run.token_budget, cancel_requested=run.cancel_requested,
        error=run.error, steps=steps,
    )


def _summaries(session: Session, kind: str) -> list[DefinitionSummary]:
    latest = (
        select(DefinitionVersion.definition_id, func.max(DefinitionVersion.version).label("version"))
        .group_by(DefinitionVersion.definition_id).subquery()
    )
    rows = session.execute(
        select(Definition.slug, Definition.name, DefinitionVersion.version, DefinitionVersion.created_at)
        .join(latest, latest.c.definition_id == Definition.id)
        .join(DefinitionVersion, (DefinitionVersion.definition_id == Definition.id) & (DefinitionVersion.version == latest.c.version))
        .where(Definition.kind == kind).order_by(Definition.slug)
    ).all()
    return [DefinitionSummary(slug=slug, name=name, latest_version=version, updated_at=at) for slug, name, version, at in rows]


def _latest(session: Session, kind: str, slug: str) -> DefinitionVersionOut:
    version = latest_version(session, kind, slug)
    if version is None:
        raise _not_found(f"{kind.title()} '{slug}'")
    return _version_out(session, version)


def _save(slug: str, document: dict[str, Any], response: Response, session: SessionDep, validate) -> DefinitionVersionOut:
    if document.get("slug", slug) != slug:
        raise _invalid([f"slug: must be '{slug}', as in the URL"])
    try:
        definition = validate({**document, "slug": slug})
        version, created = (save_skill if definition.kind == "skill" else save_workflow)(
            session, definition, LOCAL_IDENTITY, datetime.now(UTC))
    except Invalid as invalid:
        raise _invalid(invalid.errors) from None
    except VersionConflict as conflict:
        raise HTTPException(status_code=409, detail={"errors": [str(conflict)]}) from None
    if not created:
        response.status_code = 200
    return _version_out(session, version)


SAVE_RESPONSES = {200: {"description": "Identical to the latest version: nothing saved."}}


@router.get("/api/workflow-schema")
def definition_schema() -> Response:
    """The JSON Schema of a workflow document (format version 1), as published in workflow_engine/schema/."""
    return Response(content=json_schema(), media_type="application/schema+json")


@router.get("/api/skill-schema")
def skill_schema() -> Response:
    """The JSON Schema of a skill document (format version 1), as published in workflow_engine/schema/."""
    return Response(content=json_schema("skill"), media_type="application/schema+json")


@router.get("/api/workflows")
def list_workflows(session: SessionDep) -> list[DefinitionSummary]:
    return _summaries(session, "workflow")


@router.get("/api/workflows/{slug}")
def get_workflow(slug: str, session: SessionDep) -> DefinitionVersionOut:
    return _latest(session, "workflow", slug)


@router.put("/api/workflows/{slug}", status_code=201, responses=SAVE_RESPONSES)
def save_workflow_version(slug: str, document: Document, request: Request, response: Response,
                          session: SessionDep) -> DefinitionVersionOut:
    """Validate and save the document as the workflow's next version. Skill steps are checked against each skill's
    latest version. Earlier versions are never changed."""
    return _save(slug, document, response, session, lambda doc: validate_workflow(
        doc, request.app.state.workflow_registry, caps(request.app.state.settings),
        skills=lambda skill: latest_skill(session, skill)))


@router.get("/api/skills")
def list_skills(session: SessionDep) -> list[DefinitionSummary]:
    return _summaries(session, "skill")


@router.get("/api/skills/{slug}")
def get_skill(slug: str, session: SessionDep) -> DefinitionVersionOut:
    return _latest(session, "skill", slug)


@router.put("/api/skills/{slug}", status_code=201, responses=SAVE_RESPONSES)
def save_skill_version(slug: str, document: Document, request: Request, response: Response,
                       session: SessionDep) -> DefinitionVersionOut:
    """Validate and save the document as the skill's next version. Runs already queued keep the version they pinned;
    workflows are not re-checked, so a changed input or output schema shows up when a workflow is next saved or run."""
    return _save(slug, document, response, session, lambda doc: validate_skill(doc, caps(request.app.state.settings)))


@router.post("/api/workflows/{slug}/runs", status_code=202)
def start_run(slug: str, request: Request, session: SessionDep, body: RunCreate | None = None) -> WorkflowRunOut:
    """Queue a run of the latest version, pinned to the latest version of each skill it uses. A worker executes it;
    poll GET /api/workflow-runs/{id}."""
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
    try:
        run = queue_run(session, version, run_input, started_by=LOCAL_IDENTITY, token_budget=budget, now=datetime.now(UTC))
    except SkillMissing as missing:
        raise HTTPException(status_code=409, detail={"errors": [f"Cannot run '{slug}': {missing}."]}) from None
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
