"""HTTP routes for workflow and skill definitions and for runs. Validation, storage and execution belong to
workflow_engine."""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_session
from app.workflows import LOCAL_IDENTITY, caps, runner_alive
from app.models import Article
from app.workflows.assistant_cap import ASSISTANT_WORKFLOW, check_assistant_cap
from app.hunting.saved import latest_hunting_queries
from app.workflows.tool_kinds import ASSISTANT_TOOL_NAMES, Access, Kind, tool_access
from app.workflows.reviews import DecisionSummary, carry_requests, runs_with_decision, summaries
from app.workflows.saved_queries import latest_queries
from workflow_engine import (
    Invalid, SkillDefinition, VersionConflict, WorkflowDefinition, validate_skill, validate_workflow,
)
from workflow_engine.assistant_tools import ToolInfo
from workflow_engine.generate import json_schema
from workflow_engine.step_inputs import step_input
from workflow_engine.store import (
    FINISHED, Definition, DefinitionVersion, NotRerunnable, Run, SkillMissing, definition_version, definition_versions,
    StillUsed, TriggerFire, archive_definition, archived_slug, is_archived, latest_definitions, latest_skill,
    latest_version, queue_rerun, request_cancel, restore_definition, save_skill, save_workflow, step_results,
)
from workflow_engine.triggers import NoLongerFits, queue_checked_run, recent_fires

router = APIRouter(tags=["workflows"])
SessionDep = Annotated[Session, Depends(get_session)]
Document = Annotated[dict[str, Any], Body()]


class WorkflowInputOut(BaseModel):
    name: str
    type: str


class DefinitionSummary(BaseModel):
    """One library entry, from its latest version."""

    slug: str
    name: str
    description: str
    latest_version: int
    updated_at: datetime
    author: str  # who saved the latest version
    # workflows
    inputs: list[WorkflowInputOut] | None = None
    steps: int | None = None  # top-level steps
    loops: int | None = None  # for_each steps among them
    trigger: dict[str, Any] | None = None  # what starts it besides a person: {"type": "manual"} when nothing does
    # skills
    model_tier: str | None = None
    used_by: list[str] | None = None  # workflows whose latest version calls this skill
    allowed_tools: list[str] | None = None  # tools it may call (run in agent steps); empty for a plain skill
    max_turns: int | None = None
    max_step_tokens: int | None = None
    archived_at: datetime | None = None
    archived_by: str | None = None


class VersionSummary(BaseModel):
    version: int
    author: str
    created_at: datetime


class DefinitionVersionOut(BaseModel):
    slug: str
    name: str
    version: int
    author: str
    created_at: datetime
    document: dict[str, Any]
    archived_at: datetime | None = None  # set while the definition (every version of it) is archived
    archived_by: str | None = None


class RunCreate(BaseModel):
    input: dict[str, Any] = Field(default_factory=dict)
    version: int | None = Field(default=None, ge=1)  # an earlier version of the workflow; the latest when left out


class TriggerOut(BaseModel):
    """What queued a run that no person started: a new article ("article:<id>") or a scheduled day."""

    type: str  # new_article or schedule
    key: str
    fired_at: datetime


class TriggerFireOut(TriggerOut):
    """One firing of a workflow's trigger and what came of it. A fire is never repeated, whatever its status."""

    status: str  # queued, deferred (past the workflow's daily cap) or skipped (the run could not start)
    run_id: int | None  # the run it queued
    detail: str | None  # why it queued none
    article_title: str | None = None  # of a new article that still exists (untrusted, fetched text)


class StepOut(BaseModel):
    step_id: str
    item_key: str
    status: str
    output: Any
    error: str | None
    tokens_used: int
    model: str | None
    reused_from: int | None  # copied from this earlier run by a re-run, not executed again
    trace: dict[str, Any] | None = None  # an agent step's turns and tool calls
    started_at: datetime
    finished_at: datetime | None


class StepDecisionOut(BaseModel):
    """A step's `when`, as this run decided it."""

    reference: str
    compared: Any  # what the reference resolved to
    held: bool


class StepInputOut(BaseModel):
    """What a step was given, as wired: each input after its reference was resolved, before the tool or skill
    checked it or applied a default. It can hold fetched text (an article's, say), like an output: untrusted."""

    step_id: str
    item_key: str
    type: str
    input: dict[str, Any] | None  # a for_each's is {"items": ...}; null for a step its `when` skipped, or with `error`
    in_loop: bool  # a for_each sub-step, given `item`
    item: Any
    when: StepDecisionOut | None
    error: str | None  # a reference that can't be resolved


class WorkflowRunSummary(BaseModel):
    id: int
    workflow: str
    workflow_version: int
    status: str
    input: dict[str, Any]
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    current_step: str | None
    tokens_used: int
    token_budget: int
    error: str | None
    rerun_of: int | None
    trigger: TriggerOut | None = None
    workflow_name: str = ""  # the run's version's name
    article_title: str | None = None  # when the input names an article that exists (untrusted, fetched text)
    decision: DecisionSummary | None = None  # the review requests its steps asked for (app/workflows/reviews.py)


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
    rerun_of: int | None
    trigger: TriggerOut | None = None
    steps: list[StepOut]
    workflow_name: str = ""  # the run's version's name
    article_title: str | None = None  # when the input names an article that exists (untrusted, fetched text)
    decision: DecisionSummary | None = None  # the review requests its steps asked for (app/workflows/reviews.py)


def _invalid(errors: list[str]) -> HTTPException:
    return HTTPException(status_code=422, detail={"errors": errors})


def _not_found(what: str) -> HTTPException:
    return HTTPException(status_code=404, detail={"errors": [f"{what} not found."]})


def _version_out(session: Session, version: DefinitionVersion) -> DefinitionVersionOut:
    definition = session.get(Definition, version.definition_id)
    return DefinitionVersionOut(slug=definition.slug, name=version.document["name"], version=version.version,
                                author=version.author, created_at=version.created_at, document=version.document,
                                archived_at=definition.archived_at, archived_by=definition.archived_by)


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
        error=run.error, rerun_of=run.rerun_of, trigger=_triggers(session, [run.id]).get(run.id), steps=steps,
        workflow_name=str((version.document or {}).get("name") or definition.slug),
        article_title=_article_titles(session, [(run.input or {}).get("article_id")]).get((run.input or {}).get("article_id")),
        decision=summaries(session, [run.id]).get(run.id),
    )


def _triggers(session: Session, run_ids: list[int]) -> dict[int, TriggerOut]:
    """The fire that queued each of these runs, for those a trigger queued."""
    if not run_ids:
        return {}
    fires = session.scalars(select(TriggerFire).where(TriggerFire.run_id.in_(run_ids)))
    return {fire.run_id: TriggerOut(type=fire.trigger_type, key=fire.fire_key, fired_at=fire.fired_at)
            for fire in fires}


def _parsed[T: BaseModel](model: type[T], version: DefinitionVersion) -> T | None:
    """A stored document as its model, or None if it no longer validates (the format moved on since it was saved):
    the list still shows it, without the details, rather than failing for every definition."""
    try:
        return model.model_validate(version.document)
    except ValidationError:
        return None


def _summary(row: Definition, version: DefinitionVersion, **extra: Any) -> DefinitionSummary:
    document = version.document
    return DefinitionSummary(slug=row.slug, name=document.get("name", row.slug),
                             description=document.get("description", ""), latest_version=version.version,
                             updated_at=version.created_at, author=version.author, archived_at=row.archived_at,
                             archived_by=row.archived_by, **extra)


def _workflow_summaries(session: Session, archived: bool) -> list[DefinitionSummary]:
    summaries = []
    for row, version in latest_definitions(session, "workflow", archived=archived):
        workflow = _parsed(WorkflowDefinition, version)
        summaries.append(_summary(row, version) if workflow is None else _summary(
            row, version, inputs=[WorkflowInputOut(name=i.name, type=i.type) for i in workflow.inputs],
            steps=len(workflow.steps), loops=sum(step.type == "for_each" for step in workflow.steps),
            trigger=workflow.trigger.model_dump(mode="json", exclude_none=True)))
    return summaries


def _skill_summaries(session: Session, archived: bool) -> list[DefinitionSummary]:
    users: dict[str, list[str]] = {}
    for row, version in latest_definitions(session, "workflow"):
        workflow = _parsed(WorkflowDefinition, version)
        for skill in workflow.skills() if workflow else ():
            users.setdefault(skill, []).append(row.slug)
    summaries = []
    for row, version in latest_definitions(session, "skill", archived=archived):
        skill = _parsed(SkillDefinition, version)
        summaries.append(_summary(row, version, model_tier=skill.model_tier if skill else None,
                                  allowed_tools=skill.allowed_tools if skill else None,
                                  max_turns=skill.limits.max_turns if skill else None,
                                  max_step_tokens=skill.limits.max_step_tokens if skill else None,
                                  used_by=users.get(row.slug, [])))
    return summaries


def tool_callers(session: Session, tool: str) -> tuple[list[str], list[str]]:
    """The workflows whose latest version has a tool step naming `tool`, and the skills whose latest version lists it
    in allowed_tools: who gets a saved data query's next version from their next call. A latest version that no longer
    parses is left out, as the library's lists leave out its details. Parses the library on every call: fine at its
    size; index tool use if it grows."""
    workflows = [row.slug for row, version in latest_definitions(session, "workflow")
                 if (workflow := _parsed(WorkflowDefinition, version))
                 and any(step.type == "tool" and step.tool == tool for step in workflow.all_steps())]
    skills = [row.slug for row, version in latest_definitions(session, "skill")
              if (skill := _parsed(SkillDefinition, version)) and tool in (skill.allowed_tools or [])]
    return workflows, skills


def _versions(session: Session, kind: str, slug: str) -> list[VersionSummary]:
    versions = definition_versions(session, kind, slug)
    if not versions:
        raise _not_found(f"{kind.title()} '{slug}'")
    return [VersionSummary(version=v.version, author=v.author, created_at=v.created_at) for v in versions]


def _version(session: Session, kind: str, slug: str, number: int) -> DefinitionVersionOut:
    version = definition_version(session, kind, slug, number)
    if version is None:
        latest = latest_version(session, kind, slug)
        if latest is None:
            raise _not_found(f"{kind.title()} '{slug}'")
        raise HTTPException(status_code=404, detail={"errors": [
            f"{kind.title()} '{slug}' has no version {number}; the latest is version {latest.version}."]})
    return _version_out(session, version)


def _latest(session: Session, kind: str, slug: str) -> DefinitionVersionOut:
    version = latest_version(session, kind, slug)
    if version is None:
        raise _not_found(f"{kind.title()} '{slug}'")
    return _version_out(session, version)


def _validated(session: Session, kind: str, slug: str, document: dict[str, Any], validate):
    """The validated definition, or the 422 saving gives."""
    if document.get("slug", slug) != slug:
        raise _invalid([f"slug: must be '{slug}', as in the URL"])
    if is_archived(session, kind, slug):
        raise _invalid([archived_slug(kind)])
    try:
        return validate({**document, "slug": slug})
    except Invalid as invalid:
        raise _invalid(invalid.errors) from None


def _save(kind: str, slug: str, document: dict[str, Any], response: Response, session: SessionDep,
          validate) -> DefinitionVersionOut:
    definition = _validated(session, kind, slug, document, validate)
    try:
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


class ToolOut(ToolInfo):
    data_query_version: int | None = None  # a saved data query's latest version; null for any other tool
    hunting_query_version: int | None = None  # a saved hunting query's latest version; null for any other tool
    kind: Kind = "code"  # where it comes from (app/workflows/tool_kinds.py)
    access: Access | None = None  # what it touches; null only for a code tool nobody described (a test fails)
    assistant: bool = False  # one of the library assistant's own tools


class ToolDetail(ToolOut):
    workflows: list[str]  # workflows whose latest version has a tool step naming it
    skills: list[str]  # skills whose latest version lists it in allowed_tools


def _tool_outs(request: Request, session: Session) -> list[ToolOut]:
    registry = request.app.state.workflow_registry
    built_in = registry.code_tool_names()
    saved = {version.name: version.version for version in latest_queries(session)}
    hunting = {version.name: version.version for version in latest_hunting_queries(session)}
    found = []
    for tool in registry:
        data_query = None if tool.name in built_in else saved.get(tool.name)
        hunting_query = None if tool.name in built_in or data_query is not None else hunting.get(tool.name)
        kind: Kind = "data_query" if data_query is not None else "hunting_query" if hunting_query is not None else "code"
        found.append(ToolOut(name=tool.name, description=tool.description, for_agents=tool.for_agents,
                             input_schema=tool.input_schema(), output_schema=tool.output_schema(),
                             data_query_version=data_query, hunting_query_version=hunting_query, kind=kind,
                             access=tool_access(tool.name, kind),
                             assistant=kind == "code" and tool.name in ASSISTANT_TOOL_NAMES))
    return found


@router.get("/api/tools")
def list_tools(request: Request, session: SessionDep) -> list[ToolOut]:
    """Every tool a workflow step can name, by name, with its input and output JSON Schemas (the editor's palette),
    where it comes from (`kind`) and what it touches (`access`)."""
    return _tool_outs(request, session)


@router.get("/api/tools/{name}")
def get_tool(name: str, request: Request, session: SessionDep) -> ToolDetail:
    """One tool, with the workflows and agent skills whose latest versions use it."""
    tool = next((found for found in _tool_outs(request, session) if found.name == name), None)
    if tool is None:
        raise _not_found(f"Tool '{name}'")
    workflows, skills = tool_callers(session, name)
    return ToolDetail(**tool.model_dump(), workflows=workflows, skills=skills)


@router.get("/api/workflows")
def list_workflows(session: SessionDep, archived: bool = False) -> list[DefinitionSummary]:
    """The workflows in use, or with `archived` the archived ones instead."""
    return _workflow_summaries(session, archived)


@router.get("/api/workflows/{slug}")
def get_workflow(slug: str, session: SessionDep) -> DefinitionVersionOut:
    return _latest(session, "workflow", slug)


@router.get("/api/workflows/{slug}/versions")
def list_workflow_versions(slug: str, session: SessionDep) -> list[VersionSummary]:
    """Every saved version, newest first. Versions never change; each stays viewable and runnable."""
    return _versions(session, "workflow", slug)


@router.get("/api/workflows/{slug}/versions/{version}")
def get_workflow_version(slug: str, version: int, session: SessionDep) -> DefinitionVersionOut:
    return _version(session, "workflow", slug, version)


@router.get("/api/workflows/{slug}/trigger-fires")
def list_trigger_fires(
    slug: str, session: SessionDep, started: bool | None = None, limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[TriggerFireOut]:
    """The workflow's latest trigger fires, newest first. `started=false` lists only those that queued no run, which
    nothing else shows; they are not tried again."""
    if latest_version(session, "workflow", slug) is None:
        raise _not_found(f"Workflow '{slug}'")
    fires = recent_fires(session, slug, started=started, limit=limit)
    articles = {fire.id: int(number) for fire in fires
                if fire.trigger_type == "new_article" and (number := fire.fire_key.partition(":")[2]).isdecimal()}
    titles = _article_titles(session, list(articles.values()))
    return [TriggerFireOut(type=fire.trigger_type, key=fire.fire_key, fired_at=fire.fired_at, status=fire.status,
                           run_id=fire.run_id, detail=fire.detail, article_title=titles.get(articles.get(fire.id)))
            for fire in fires]


@router.put("/api/workflows/{slug}", status_code=201, responses=SAVE_RESPONSES)
def save_workflow_version(slug: str, document: Document, request: Request, response: Response,
                          session: SessionDep) -> DefinitionVersionOut:
    """Validate and save the document as the workflow's next version. Skill steps are checked against each skill's
    latest version. Earlier versions are never changed."""
    return _save("workflow", slug, document, response, session, _workflow_validator(request, session))


class CheckOut(BaseModel):
    errors: list[str]  # always empty: a document with problems gets the 422 saving would give


@router.post("/api/workflows/{slug}/validate", responses={422: {"description": "The problems saving would report."}})
def check_workflow(slug: str, document: Document, request: Request, session: SessionDep) -> CheckOut:
    """Validate the document exactly as saving it as the workflow's next version would, without saving anything."""
    _validated(session, "workflow", slug, document, _workflow_validator(request, session))
    return CheckOut(errors=[])


def _workflow_validator(request: Request, session: Session):
    return lambda doc: validate_workflow(
        doc, request.app.state.workflow_registry, caps(request.app.state.settings),
        skills=lambda skill: latest_skill(session, skill))


@router.get("/api/skills")
def list_skills(session: SessionDep, archived: bool = False) -> list[DefinitionSummary]:
    """The skills in use, or with `archived` the archived ones instead."""
    return _skill_summaries(session, archived)


@router.get("/api/skills/{slug}")
def get_skill(slug: str, session: SessionDep) -> DefinitionVersionOut:
    return _latest(session, "skill", slug)


@router.get("/api/skills/{slug}/versions")
def list_skill_versions(slug: str, session: SessionDep) -> list[VersionSummary]:
    """Every saved version, newest first."""
    return _versions(session, "skill", slug)


@router.get("/api/skills/{slug}/versions/{version}")
def get_skill_version(slug: str, version: int, session: SessionDep) -> DefinitionVersionOut:
    return _version(session, "skill", slug, version)


@router.post("/api/workflows/{slug}/archive", responses={409: {"description": "The assistant's own workflow."}})
def archive_workflow(slug: str, session: SessionDep) -> DefinitionVersionOut:
    """Take a workflow out of use: out of the library, its trigger off, no new runs or saves until it is restored. Runs
    already queued carry on; its versions and runs stay."""
    if slug == ASSISTANT_WORKFLOW:
        raise HTTPException(status_code=409, detail={"errors": ["The library assistant runs on this workflow, so it can't be archived."]})
    return _archive(session, "workflow", slug)


@router.post("/api/skills/{slug}/archive", responses={409: {"description": "Workflows in use call it."}})
def archive_skill(slug: str, session: SessionDep) -> DefinitionVersionOut:
    """Take a skill out of use. Refused while a workflow in use calls it."""
    return _archive(session, "skill", slug)


@router.post("/api/workflows/{slug}/restore")
def restore_workflow(slug: str, session: SessionDep) -> DefinitionVersionOut:
    """Put an archived workflow back in use as it was, its trigger included."""
    return _restore(session, "workflow", slug)


@router.post("/api/skills/{slug}/restore")
def restore_skill(slug: str, session: SessionDep) -> DefinitionVersionOut:
    return _restore(session, "skill", slug)


def _archive(session: Session, kind: str, slug: str) -> DefinitionVersionOut:
    try:
        archive_definition(session, kind, slug, by=LOCAL_IDENTITY, now=datetime.now(UTC))
    except LookupError:
        raise _not_found(f"{kind.title()} '{slug}'") from None
    except StillUsed as used:
        raise HTTPException(status_code=409, detail={"errors": [
            f"Still used by {', '.join(used.workflows)}. Change or archive {'that workflow' if len(used.workflows) == 1 else 'those workflows'} first."]}) from None
    return _latest(session, kind, slug)


def _restore(session: Session, kind: str, slug: str) -> DefinitionVersionOut:
    try:
        restore_definition(session, kind, slug)
    except LookupError:
        raise _not_found(f"{kind.title()} '{slug}'") from None
    return _latest(session, kind, slug)


@router.put("/api/skills/{slug}", status_code=201, responses=SAVE_RESPONSES)
def save_skill_version(slug: str, document: Document, request: Request, response: Response,
                       session: SessionDep) -> DefinitionVersionOut:
    """Validate and save the document as the skill's next version. Runs already queued keep the version they pinned;
    workflows are not re-checked, so a changed input or output schema shows up when a workflow is next saved or run."""
    return _save("skill", slug, document, response, session,
                 lambda doc: validate_skill(doc, caps(request.app.state.settings), request.app.state.workflow_registry))


@router.post("/api/workflows/{slug}/runs", status_code=202,
             responses={409: {"description": "The version no longer fits the current skills or tools."},
                        429: {"description": "The assistant's messages for today are used up."}})
def start_run(slug: str, request: Request, session: SessionDep, body: RunCreate | None = None) -> WorkflowRunOut:
    """Queue a run of the latest version (or of `version`), pinned to the latest version of each skill it uses. The
    version is checked against those skills and the registered tools first: one that no longer fits (a skill gained a
    required input, a tool was removed) is refused with the reasons, rather than failing part way. A worker executes
    the run; poll GET /api/workflow-runs/{id}."""
    body = body or RunCreate()
    if body.version is None:
        version = latest_version(session, "workflow", slug)
        if version is None:
            raise _not_found(f"Workflow '{slug}'")
    else:
        version = definition_version(session, "workflow", slug, body.version)
        if version is None:
            _version(session, "workflow", slug, body.version)  # raises the 404 that says what exists
    return queue_version(session, request, slug, version, body.input)


def queue_version(session: Session, request: Request, slug: str, version: DefinitionVersion,
                  given: dict[str, Any]) -> WorkflowRunOut:
    """Queue a run of `version` with `given` input: the input is validated, the version is checked against the
    current skills and tools (409 with the reasons when it no longer fits), the budget is clamped to the platform
    maximum, and the assistant's daily cap applies (429)."""
    now = datetime.now(UTC)
    settings = request.app.state.settings
    if is_archived(session, "workflow", slug):
        raise HTTPException(status_code=409, detail={"errors": ["This workflow is archived. Restore it to run it."]})
    check_assistant_cap(session, settings, slug, now)
    try:
        run = queue_checked_run(session, version, given, request.app.state.workflow_registry,
                                max_budget=settings.workflow_max_token_budget, started_by=LOCAL_IDENTITY, now=now)
    except NoLongerFits as invalid:
        raise HTTPException(status_code=409, detail={"errors": [
            f"Version {version.version} of '{slug}' no longer fits the current skills or tools; save a corrected "
            "version to run it.", *invalid.errors]}) from None
    except Invalid as invalid:
        raise _invalid(invalid.errors) from None
    except SkillMissing as missing:
        raise HTTPException(status_code=409, detail={"errors": [f"Cannot run '{slug}': {missing}."]}) from None
    return _run_out(session, run)


# The Runs page's status filters: each a group of run statuses, or one status by name.
STATUS_GROUPS = {
    "active": ("queued", "running"),
    "attention": ("failed", "partially_succeeded", "cancelled"),
    "finished": ("succeeded", "partially_succeeded"),
}

# Run inputs are JSON, which the engine never queries by path in SQL (it must work the same on SQL Server), so an
# input filter scans this many of the workflow's newest runs.
RUN_SCAN = 1000


@router.get("/api/workflow-runs")
def list_runs(session: SessionDep, workflow: str | None = None, article_id: int | None = None,
              status: str | None = None, decision: Literal["waiting", "approved", "rejected"] | None = None,
              limit: Annotated[int, Query(ge=1, le=100)] = 20) -> list[WorkflowRunSummary]:
    """Runs, newest first: one workflow's, or without `workflow` every workflow's but the library assistant's own
    (its replies are read on the assistant page); with `article_id`, only runs whose input names that article; with
    `status`, only runs in that status, or in a group of them: `active` (queued or running), `attention` (failed,
    finished with errors or cancelled) or `finished` (succeeded, with or without errors); with `decision`, only runs
    whose steps asked for a review request in that state (`waiting`, `approved`, `rejected`)."""
    query = (
        select(Run, DefinitionVersion.version, Definition.slug)
        .join(DefinitionVersion, DefinitionVersion.id == Run.workflow_version_id)
        .join(Definition, Definition.id == DefinitionVersion.definition_id)
        .where(Definition.kind == "workflow")
    )
    query = query.where(Definition.slug == workflow) if workflow is not None else query.where(
        Definition.slug != ASSISTANT_WORKFLOW)
    if status is not None:
        query = query.where(Run.status.in_(STATUS_GROUPS.get(status, (status,))))
    if decision is not None:
        query = query.where(Run.id.in_(runs_with_decision(decision)))
    # Only an article filter reads the input in Python; otherwise the database stops at `limit`.
    rows = session.execute(query.order_by(Run.id.desc()).limit(RUN_SCAN if article_id is not None else limit)).all()
    found, version_ids = [], {}
    for run, version, slug in rows:
        if article_id is not None and (run.input or {}).get("article_id") != article_id:
            continue
        found.append(WorkflowRunSummary(
            id=run.id, workflow=slug, workflow_version=version, status=run.status, input=run.input,
            queued_at=run.queued_at, started_at=run.started_at, finished_at=run.finished_at,
            current_step=run.current_step, tokens_used=run.tokens_used, token_budget=run.token_budget,
            error=run.error, rerun_of=run.rerun_of))
        version_ids[run.id] = run.workflow_version_id
        if len(found) == limit:
            break
    names = _version_names(session, set(version_ids.values()))
    for run in found:
        run.workflow_name = names.get(version_ids[run.id]) or run.workflow
    triggers = _triggers(session, [run.id for run in found])
    titles = _article_titles(session, [run.input.get("article_id") for run in found])
    decisions = summaries(session, [run.id for run in found])
    for run in found:
        run.trigger = triggers.get(run.id)
        run.article_title = titles.get(run.input.get("article_id"))
        run.decision = decisions.get(run.id)
    return found


def _version_names(session: Session, ids: set[int]) -> dict[int, str]:
    """The names these workflow versions give themselves, reading each distinct version's document once."""
    if not ids:
        return {}
    rows = session.execute(select(DefinitionVersion.id, DefinitionVersion.document).where(DefinitionVersion.id.in_(ids)))
    return {version_id: str((document or {}).get("name") or "") for version_id, document in rows}


def _article_titles(session: Session, ids: list[Any]) -> dict[int, str]:
    """The titles of the articles these run inputs name, in one query; ids that aren't integers are skipped."""
    wanted = {value for value in ids if isinstance(value, int) and not isinstance(value, bool)}
    if not wanted:
        return {}
    return dict(session.execute(select(Article.id, Article.title).where(Article.id.in_(wanted))).all())


@router.get("/api/workflow-runs/{run_id}")
def get_run(run_id: int, session: SessionDep) -> WorkflowRunOut:
    run = session.get(Run, run_id)
    if run is None:
        raise _not_found(f"Workflow run {run_id}")
    return _run_out(session, run)


@router.get("/api/workflow-runs/{run_id}/steps/{step_id}/input",
            responses={409: {"description": "The run's workflow version no longer reads as a workflow."}})
def get_step_input(run_id: int, step_id: str, session: SessionDep, item_key: str = "") -> StepInputOut:
    """What one step of a run was given, and what its `when` compared: worked out again from the run's pinned
    version, its input and the stored outputs of the steps before it (`workflow_engine.step_inputs`); nothing about
    it is stored. `item_key` names the item for a step inside a for_each. Apart from the run route because an input
    repeats earlier outputs (an article's text, say), and that route is polled."""
    run = session.get(Run, run_id)
    if run is None:
        raise _not_found(f"Workflow run {run_id}")
    definition = _parsed(WorkflowDefinition, session.get(DefinitionVersion, run.workflow_version_id))
    if definition is None:
        raise HTTPException(status_code=409, detail={"errors": [
            f"Workflow run {run_id}'s version no longer reads as a workflow, so its steps' inputs can't be worked out."]})
    try:
        given = step_input(definition, run.input, step_results(session, run_id), step_id, item_key)
    except LookupError as missing:
        raise HTTPException(status_code=404, detail={"errors": [f"{str(missing)[0].upper()}{str(missing)[1:]}."]}) from None
    return StepInputOut.model_validate(given, from_attributes=True)


@router.post("/api/workflow-runs/{run_id}/rerun", status_code=202,
             responses={409: {"description": "The run succeeded, or has not finished."}})
def rerun(run_id: int, request: Request, session: SessionDep) -> WorkflowRunOut:
    """Queue a run of the same workflow version, input and skill versions as a failed, cancelled or partially
    succeeded run. Steps and for_each items that succeeded there are reused; the rest run again, with a fresh budget."""
    source = session.get(Run, run_id)
    if source is None:
        raise _not_found(f"Workflow run {run_id}")
    version = session.get(DefinitionVersion, source.workflow_version_id)
    check_assistant_cap(session, request.app.state.settings, session.get(Definition, version.definition_id).slug,
                        datetime.now(UTC))
    budget = min(WorkflowDefinition.model_validate(version.document).limits.token_budget,
                 request.app.state.settings.workflow_max_token_budget)
    try:
        run = queue_rerun(session, run_id, started_by=LOCAL_IDENTITY, token_budget=budget, now=datetime.now(UTC))
    except NotRerunnable as refused:
        raise HTTPException(status_code=409, detail={"errors": [f"{str(refused)[0].upper()}{str(refused)[1:]}."]}) from None
    carry_requests(session, run_id, run.id)  # a copied request_review step asks nothing; its requests carry over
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
