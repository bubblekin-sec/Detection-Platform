"""HTTP routes for review requests (app/workflows/reviews.py): read them, count those waiting, and decide one, once."""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import ReviewRequest
from app.workflows import LOCAL_IDENTITY
from app.workflows.reviews import MAX_NOTE, AlreadyDecided, Decision, NotFound, decide, requests_of_run, waiting_count

router = APIRouter(tags=["review requests"])
SessionDep = Annotated[Session, Depends(get_session)]


class ReviewRequestOut(BaseModel):
    id: int
    run_id: int  # the run that filed it; a re-run that found it lists it too (`?run_id=`)
    step_id: str
    subject: str
    title: str
    question: str
    evidence: Any  # wired from earlier steps: untrusted
    status: Literal["waiting", "approved", "rejected"]
    note: str | None
    decided_by: str | None
    decided_at: datetime | None
    created_at: datetime


class ReviewCounts(BaseModel):
    waiting: int


class DecisionIn(BaseModel):
    decision: Decision
    note: str | None = Field(default=None, max_length=MAX_NOTE)


def _out(request: ReviewRequest) -> ReviewRequestOut:
    return ReviewRequestOut.model_validate(request, from_attributes=True)


@router.get("/api/review-requests")
def list_requests(session: SessionDep, run_id: int | None = None,
                  status: Literal["waiting", "approved", "rejected"] | None = None,
                  limit: Annotated[int, Query(ge=1, le=100)] = 50) -> list[ReviewRequestOut]:
    """Review requests, newest first (at most `limit`); with `run_id`, every one that run asked for (filed, found or
    carried from the run it re-runs), in the order they were filed; with `status`, only those in it."""
    if run_id is not None:
        found = requests_of_run(session, run_id)
        return [_out(request) for request in found if status is None or request.status == status]
    query = select(ReviewRequest).order_by(ReviewRequest.id.desc()).limit(limit)
    if status is not None:
        query = query.where(ReviewRequest.status == status)
    return [_out(request) for request in session.scalars(query)]


@router.get("/api/review-requests/counts")
def count_requests(session: SessionDep) -> ReviewCounts:
    """How many review requests wait for a decision: the Runs tab's badge."""
    return ReviewCounts(waiting=waiting_count(session))


@router.get("/api/review-requests/{request_id}")
def get_request(request_id: int, session: SessionDep) -> ReviewRequestOut:
    request = session.get(ReviewRequest, request_id)
    if request is None:
        raise HTTPException(status_code=404, detail={"errors": [f"Review request {request_id} not found."]})
    return _out(request)


@router.post("/api/review-requests/{request_id}/decision",
             responses={409: {"description": "The request was decided already; nothing was changed."}})
def decide_request(request_id: int, body: DecisionIn, session: SessionDep) -> ReviewRequestOut:
    """Approve or reject a waiting request with an optional note, recorded with who and when. A request is decided
    once: a second decision answers 409 and changes nothing. Nothing runs after it; the run has finished."""
    try:
        request = decide(session, request_id, body.decision, body.note, LOCAL_IDENTITY, datetime.now(UTC))
    except NotFound:
        raise HTTPException(status_code=404, detail={"errors": [f"Review request {request_id} not found."]}) from None
    except AlreadyDecided as decided:
        earlier = decided.request
        raise HTTPException(status_code=409, detail={"errors": [
            f"Already decided: {earlier.status} by {earlier.decided_by} at {earlier.decided_at.astimezone(UTC):%Y-%m-%d %H:%M} UTC. "
            "This decision was not saved."]}) from None
    return _out(request)
