"""A person's decision as part of a workflow: the `request_review` tool and the review requests it files.

A workflow's last step calls `request_review` (a fixed tool step; agents can't call it) with a title, the question and
the evidence wired from earlier steps. It files a `ReviewRequest` and the run finishes: nothing pauses, and nothing in
the run waits for the answer (agentic workbench Q1; WB 17 stands). A person approves or rejects it once, with a note,
on the run page; the request records who and when. A run that pauses until a decision is a later engine change.

A decision covers one title, question and evidence snapshot per chain, step and subject.
A copied step links its original request in the same transaction that records the copy.
"""

import hashlib
import json
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, event, func, literal, select, update
from sqlalchemy.sql import Select
from sqlalchemy.dialects.postgresql import distinct_on, insert
from sqlalchemy.orm import Session, sessionmaker

from app.models import ReviewRequest, ReviewRequestRun
from app.text import lone_surrogates, without_invisible
from app.workflows.drafts import origin_run
from workflow_engine import ToolContext, ToolError, ToolRegistry
from workflow_engine.store import StepResult

MAX_TITLE = 200
MAX_QUESTION = 2000
MAX_SUBJECT = 200
MAX_NOTE = 5000
MAX_EVIDENCE_CHARS = 1_000_000  # as JSON; a hunting query's rows fit

Decision = Literal["approved", "rejected"]


class ReviewRequestInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=MAX_TITLE,
                       description="What is to be decided, in a few words: 'Elevated risk on WS-0142'.")
    question: str = Field(min_length=1, max_length=MAX_QUESTION,
                          description="The question a person answers by approving or rejecting.")
    evidence: Any = Field(default=None, description="What the decision rests on: an earlier step's output, or part "
                                                    "of it ($steps.<id>.output...). Shown as untrusted data.")
    subject: str = Field(default="", max_length=MAX_SUBJECT,
                         description="What this request is about, when one step asks about several (each item of a "
                                     "for_each). Changed wording or evidence requires a new decision.")


class ReviewRequestOutput(BaseModel):
    review_id: int
    status: Literal["waiting", "approved", "rejected"]
    created: bool  # false when a re-run found the request already filed


class DecisionSummary(BaseModel):
    """A run's review requests in brief, for its page and the Runs list."""

    status: Literal["waiting", "approved", "rejected"]  # waiting while any waits, else the latest decision's
    count: int
    waiting: int
    decided_by: str | None  # the latest decision's
    decided_at: datetime | None


class NotFound(Exception):
    pass


class AlreadyDecided(Exception):
    def __init__(self, request: ReviewRequest):
        super().__init__(f"Review request {request.id} was already {request.status}")
        self.request = request


def file_request(session: Session, run_id: int, step_id: str, given: ReviewRequestInput) -> tuple[ReviewRequest, bool]:
    """File the request for this run's chain, step and subject, or find the one filed already; record that this run
    asked. Committed. Safe against a concurrent filing of the same key (the insert does nothing and the row is read)."""
    problems = lone_surrogates(given.evidence, "evidence") + nul_characters(given.evidence, "evidence")
    title, question = without_invisible(given.title).strip(), without_invisible(given.question).strip()
    problems += [f"{name}: is empty once control and invisible characters are removed"
                 for name, value in (("title", title), ("question", question)) if not value]
    if problems:
        raise ToolError("; ".join(problems))
    size = len(json.dumps(given.evidence, ensure_ascii=False, default=str))
    if size > MAX_EVIDENCE_CHARS:
        raise ToolError(f"The evidence is {size:,} characters as JSON; at most {MAX_EVIDENCE_CHARS:,} are kept. Wire "
                        "a smaller part of the earlier output.")
    origin = origin_run(session, run_id)
    subject = without_invisible(given.subject)
    snapshot = json.dumps([title, question, given.evidence], sort_keys=True, separators=(",", ":"), default=str)
    material_hash = hashlib.sha256(snapshot.encode()).hexdigest()
    inserted = session.execute(
        insert(ReviewRequest)
        .values(run_id=run_id, origin_run_id=origin, step_id=step_id, subject=subject,
                title=title, question=question, material_hash=material_hash,
                evidence=given.evidence, status="waiting")
        .on_conflict_do_nothing(constraint="uq_review_requests_material")
        .returning(ReviewRequest.id)
    ).scalar_one_or_none()
    request = session.scalars(select(ReviewRequest).where(
        ReviewRequest.origin_run_id == origin, ReviewRequest.step_id == step_id, ReviewRequest.subject == subject,
        ReviewRequest.material_hash == material_hash,
    )).one()
    session.execute(insert(ReviewRequestRun).values(review_request_id=request.id, run_id=run_id).on_conflict_do_nothing())
    session.commit()
    return request, inserted is not None


def decide(session: Session, request_id: int, decision: Decision, note: str | None, by: str, now: datetime) -> ReviewRequest:
    """Approve or reject a waiting request, once. A conditional update, so of two decisions sent together one wins and
    the other raises AlreadyDecided. Committed."""
    note = without_invisible(note or "").strip() or None  # no NUL or half surrogate reaches the database
    changed = session.execute(
        update(ReviewRequest)
        .where(ReviewRequest.id == request_id, ReviewRequest.status == "waiting")
        .values(status=decision, note=note, decided_by=by, decided_at=now)
    ).rowcount
    session.commit()
    request = session.get(ReviewRequest, request_id, populate_existing=True)
    if request is None:
        raise NotFound(f"Review request {request_id}")
    if not changed:
        raise AlreadyDecided(request)
    return request


def requests_of_run(session: Session, run_id: int) -> list[ReviewRequest]:
    """The requests this run's steps asked for, in the order they were filed."""
    return list(session.scalars(
        select(ReviewRequest).join(ReviewRequestRun, ReviewRequestRun.review_request_id == ReviewRequest.id)
        .where(ReviewRequestRun.run_id == run_id).order_by(ReviewRequest.id)))


def summaries(session: Session, run_ids: list[int]) -> dict[int, DecisionSummary]:
    """Each of these runs' requests in brief; runs that asked for none are left out."""
    if not run_ids:
        return {}
    rows = session.execute(
        select(ReviewRequestRun.run_id, ReviewRequest)
        .join(ReviewRequest, ReviewRequest.id == ReviewRequestRun.review_request_id)
        .where(ReviewRequestRun.run_id.in_(run_ids)).order_by(ReviewRequest.id)).all()
    found: dict[int, list[ReviewRequest]] = {}
    for run_id, request in rows:
        found.setdefault(run_id, []).append(request)
    return {run_id: summary(requests) for run_id, requests in found.items()}


def summary(requests: list[ReviewRequest]) -> DecisionSummary:
    waiting = sum(1 for request in requests if request.status == "waiting")
    decided = [request for request in requests if request.decided_at is not None]
    latest = max(decided, key=lambda request: request.decided_at) if decided else None
    return DecisionSummary(status="waiting" if waiting or latest is None else latest.status, count=len(requests),
                           waiting=waiting, decided_by=latest.decided_by if latest else None,
                           decided_at=latest.decided_at if latest else None)


def runs_with_decision(status: str) -> Select:
    """The ids of runs whose summary has this status, as a subquery for the Runs list's filter: `waiting` while any
    of a run's requests waits; otherwise the status of its latest decision (PostgreSQL's DISTINCT ON)."""
    waiting = (select(ReviewRequestRun.run_id)
               .join(ReviewRequest, ReviewRequest.id == ReviewRequestRun.review_request_id)
               .where(ReviewRequest.status == "waiting"))
    if status == "waiting":
        return waiting
    latest = (select(ReviewRequestRun.run_id.label("run_id"), ReviewRequest.status.label("status"))
              .join(ReviewRequest, ReviewRequest.id == ReviewRequestRun.review_request_id)
              .where(ReviewRequest.decided_at.is_not(None))
              .ext(distinct_on(ReviewRequestRun.run_id))
              .order_by(ReviewRequestRun.run_id, ReviewRequest.decided_at.desc(), ReviewRequest.id.desc())
              .subquery())
    return select(latest.c.run_id).where(latest.c.status == status, latest.c.run_id.not_in(waiting))


def _after_flush(session: Session, flush_context) -> None:
    for row in session.new:
        if isinstance(row, StepResult) and row.reused_from is not None:
            _link_copied_review(session.connection(), row)


def _link_copied_review(connection: Connection, step: StepResult) -> None:
    """Copied results bypass the tool. Only link a request belonging to this source run and step."""
    if not isinstance(step.output, dict):
        return
    request_id = step.output.get("review_id")
    if type(request_id) is not int or not 0 < request_id <= 2_147_483_647:
        return
    source = (select(ReviewRequest.id, literal(step.run_id))
              .join(ReviewRequestRun, ReviewRequestRun.review_request_id == ReviewRequest.id)
              .where(ReviewRequestRun.run_id == step.reused_from, ReviewRequest.id == request_id,
                     ReviewRequest.step_id == step.step_id))
    connection.execute(insert(ReviewRequestRun).from_select(["review_request_id", "run_id"], source)
                       .on_conflict_do_nothing())


def nul_characters(value: Any, path: str) -> list[str]:
    """`path: message` for each string or key holding a NUL character, which PostgreSQL's JSONB refuses."""
    if isinstance(value, str):
        return [f"{path}: holds a NUL character, which can't be stored"] if "\x00" in value else []
    if isinstance(value, dict):
        problems = []
        for key, item in value.items():
            child = f"{path}.{without_invisible(str(key))}"
            if isinstance(key, str) and "\x00" in key:
                problems.append(f"{child}: the name holds a NUL character, which can't be stored")
            problems.extend(nul_characters(item, child))
        return problems
    if isinstance(value, list):
        return [problem for index, item in enumerate(value) for problem in nul_characters(item, f"{path}.{index}")]
    return []


def waiting_count(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(ReviewRequest).where(ReviewRequest.status == "waiting")) or 0


def register_review_tools(registry: ToolRegistry, session_factory: sessionmaker[Session]) -> None:
    # Only this host's sessions own review tables. Engine-only sessions must never query them.
    if not event.contains(session_factory, "after_flush", _after_flush):
        event.listen(session_factory, "after_flush", _after_flush)

    @registry.tool(
        name="request_review",
        description="Ask a person to decide: files a review request with a title, the question and the evidence "
                    "(wired from earlier steps), which a person approves or rejects with a note on the run page. The "
                    "run finishes; nothing in it waits for the answer, so make this the workflow's last step. A re-run "
                    "reuses a request only for identical title, question, subject and evidence. Calls no model.",
        input_model=ReviewRequestInput, output_model=ReviewRequestOutput,
    )
    def request_review(given: ReviewRequestInput, context: ToolContext) -> ReviewRequestOutput:
        with session_factory() as session:
            request, created = file_request(session, context.run_id, context.step_id, given)
            return ReviewRequestOutput(review_id=request.id, status=request.status, created=created)
