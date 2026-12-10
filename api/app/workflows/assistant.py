"""HTTP routes for the library assistant: send a message, read the drafts it saved, and the tool set it uses.

A message queues one run of the seeded `assistant` workflow (an agent step with the engine's assistant tools,
workflow_engine/assistant_tools.py), which a worker executes like any run, so the API never calls a model. The browser
polls GET /api/workflow-runs/{id} for the reply and GET /api/drafts?run_id= for the drafts. Drafts are never
runnable: a person opens one in the editor and saving it there creates the version.
"""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_session
from app.workflows.assistant_cap import ASSISTANT_WORKFLOW, check_assistant_cap, sent_today
from app.hunting.saved import latest_hunting_query
from app.workflows.hunting_drafts import HUNTING_QUERY_DRAFT
from app.workflows.query_drafts import DATA_QUERY_DRAFT
from app.workflows.router import WorkflowRunOut, _not_found, queue_version
from app.workflows.saved_queries import latest_query
from workflow_engine.assistant_tools import assistant_tool_specs
from workflow_engine.store import RUN_REQUEST, Draft, drafts_for_run, get_draft, latest_version

router = APIRouter(tags=["assistant"])
SessionDep = Annotated[Session, Depends(get_session)]


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(max_length=4000)


class Editing(BaseModel):
    """The workflow open in the editor, as it is there now. The document travels as JSON text: skill schemas are closed,
    so a free-form object can't be a skill's input, and the run then keeps exactly what the assistant was shown."""

    document: str = Field(min_length=1, max_length=100_000)
    selected_step: str | None = Field(default=None, max_length=63)
    problems: list[Annotated[str, Field(max_length=500)]] = Field(default_factory=list, max_length=20)


class MessageIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation: list[Turn] = Field(default_factory=list, max_length=10)  # earlier messages, oldest first
    editing: Editing | None = None  # sent from the editor: the assistant changes this document


class DraftOut(BaseModel):
    id: int
    kind: str
    slug: str
    name: str
    note: str
    author: str
    run_id: int | None
    created_at: datetime
    document: dict[str, Any]
    base_version: int | None  # the latest saved version when the draft was made; None: new to the library
    latest_version: int | None  # the latest saved version now; newer than base_version: saving drops its changes


def _draft_out(session: Session, draft: Draft) -> DraftOut:
    if draft.kind == DATA_QUERY_DRAFT:  # this host's kinds: their versions are saved queries, not definitions
        latest = latest_query(session, draft.slug)
    elif draft.kind == HUNTING_QUERY_DRAFT:
        latest = latest_hunting_query(session, draft.slug)
    elif draft.kind == RUN_REQUEST:  # a proposed run: the workflow's latest version, beside the one it would run
        latest = latest_version(session, "workflow", draft.slug)
    else:
        latest = latest_version(session, draft.kind, draft.slug)
    return DraftOut(id=draft.id, kind=draft.kind, slug=draft.slug, name=draft.name, note=draft.note,
                    author=draft.author, base_version=draft.base_version, run_id=draft.run_id, created_at=draft.created_at, document=draft.document,
                    latest_version=latest.version if latest else None)


@router.post("/api/assistant/messages", status_code=202, responses={
    409: {"description": "The assistant workflow is not seeded, or no longer fits its skill or tools."},
    429: {"description": "Today's assistant messages are used up (ASSISTANT_MAX_MESSAGES_PER_DAY)."},
})
def send_message(body: MessageIn, request: Request, session: SessionDep) -> WorkflowRunOut:
    """Queue one assistant reply. A worker runs it; poll GET /api/workflow-runs/{id} for the reply (the `reply` step's
    output) and GET /api/drafts?run_id={id} for the drafts it saved."""
    check_assistant_cap(session, request.app.state.settings, ASSISTANT_WORKFLOW, datetime.now(UTC))
    version = latest_version(session, "workflow", ASSISTANT_WORKFLOW)
    if version is None:
        raise HTTPException(status_code=409, detail={"errors": [
            "The assistant workflow is not in the library. Run `python -m app.cli seed-workflows`."]})
    if body.editing is not None and not any(
            given.get("name") == "editing" for given in version.document.get("inputs") or []):
        raise HTTPException(status_code=409, detail={"errors": [
            "This library's assistant was saved before it could read an open workflow. Save the skill and workflow in "
            "app/workflows/seed/ (assistant.skill.json, then assistant.workflow.json) as new versions."]})
    return queue_version(session, request, ASSISTANT_WORKFLOW, version, body.model_dump(mode="json", exclude_none=True))


class UsageOut(BaseModel):
    limit: int  # messages a UTC day (ASSISTANT_MAX_MESSAGES_PER_DAY); 0: the assistant is off
    left: int


@router.get("/api/assistant/usage")
def usage(request: Request, session: SessionDep) -> UsageOut:
    """How many of today's assistant messages are left. Every run of the assistant counts, however it was queued."""
    limit = request.app.state.settings.assistant_max_messages_per_day
    return UsageOut(limit=limit, left=max(0, limit - sent_today(session, datetime.now(UTC))))


@router.get("/api/drafts")
def list_drafts(run_id: int, session: SessionDep) -> list[DraftOut]:
    """The drafts one assistant run saved, oldest first."""
    return [_draft_out(session, draft) for draft in drafts_for_run(session, run_id)]


@router.get("/api/drafts/{draft_id}")
def read_draft(draft_id: int, session: SessionDep) -> DraftOut:
    draft = get_draft(session, draft_id)
    if draft is None:
        raise _not_found(f"Draft {draft_id}")
    return _draft_out(session, draft)


@router.get("/api/assistant/tools")
def assistant_tools() -> list[dict[str, Any]]:
    """The assistant tool set as a chatbot registers it (name, description, input and output JSON Schemas)."""
    return assistant_tool_specs()
