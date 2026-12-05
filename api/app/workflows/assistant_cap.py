"""The library assistant's daily message cap (ASSISTANT_MAX_MESSAGES_PER_DAY).

Every way a run of the `assistant` workflow can be queued checks it: a message (POST /api/assistant/messages), a run
started from the library (POST /api/workflows/assistant/runs), a re-run, and a trigger (a fire is then recorded
`skipped` with the reason, app/workflows/triggers.py). Counting and queueing are not one atomic
step, so two requests at the same moment may both get the last message; the cap bounds spending, it doesn't meter it.
"""

from datetime import UTC, datetime, time

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from workflow_engine.store import Definition, DefinitionVersion, Run

ASSISTANT_WORKFLOW = "assistant"


def sent_today(session: Session, now: datetime) -> int:
    midnight = datetime.combine(now.astimezone(UTC).date(), time(), tzinfo=UTC)
    return session.scalar(
        select(func.count()).select_from(Run)
        .join(DefinitionVersion, DefinitionVersion.id == Run.workflow_version_id)
        .join(Definition, Definition.id == DefinitionVersion.definition_id)
        .where(Definition.kind == "workflow", Definition.slug == ASSISTANT_WORKFLOW, Run.queued_at >= midnight)
    ) or 0


def check_assistant_cap(session: Session, settings: Settings, workflow: str, now: datetime) -> None:
    """Raise 429 when `workflow` is the assistant and today's messages are used up (or the cap is 0)."""
    reason = assistant_cap_reason(session, settings, workflow, now)
    if reason is not None:
        raise HTTPException(status_code=429, detail={"errors": [reason]})


def assistant_cap_reason(session: Session, settings: Settings, workflow: str, now: datetime) -> str | None:
    """Why a run of `workflow` may not be queued now under the assistant's cap; None when it may (or isn't the
    assistant). Triggers record it as the reason a fire was skipped."""
    if workflow != ASSISTANT_WORKFLOW:
        return None
    limit = settings.assistant_max_messages_per_day
    if limit == 0:
        return "The assistant is turned off on this platform (ASSISTANT_MAX_MESSAGES_PER_DAY=0)."
    if sent_today(session, now) >= limit:
        return f"The assistant's {limit} messages for today are used up; it takes messages again after midnight UTC."
    return None
