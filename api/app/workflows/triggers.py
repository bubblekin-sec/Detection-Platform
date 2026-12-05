"""When this platform fires workflow triggers (the engine's workflow_engine/triggers.py decides what a fire does).

- new_article: after fetch stores articles, each one the priority gate lets through (at or above any scoring
  profile's threshold, app/pipeline/auto_queue.py) fires every workflow whose latest version has a new_article trigger,
  highest score first. Called from ingest; never fails the fetch.
- schedule: the worker calls `fire_schedules` on every pass.
Both are capped per workflow per UTC day by WORKFLOW_TRIGGERED_RUNS_MAX_PER_DAY (0 = off), and runs of the assistant
also by its own daily cap. The enterprise calls these from wherever its articles arrive and from its background thread.
"""

from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.config import Settings
from app.pipeline.auto_queue import passed_gate
from app.workflows.assistant_cap import assistant_cap_reason
from workflow_engine import ToolRegistry
from workflow_engine.store import QUEUED
from workflow_engine.triggers import fire_due_schedules, fire_trigger, triggered_workflows


def fire_new_article_triggers(
    session: Session, article_ids: list[int], registry: ToolRegistry, settings: Settings, now: datetime | None = None,
    on_queued: Callable[[], None] = lambda: None,
) -> int:
    """Fire new-article triggers for these freshly stored articles; returns how many runs were queued. `on_queued` is
    called as each one commits, so a caller can count runs already queued if a later fire raises."""
    if settings.workflow_triggered_runs_max_per_day == 0 or not article_ids:
        return 0
    workflows = triggered_workflows(session, "new_article")
    articles = passed_gate(session, article_ids) if workflows else []
    now = now or datetime.now(UTC)
    queued = 0
    for slug, version, definition in workflows:
        for article_id in articles:
            fire = fire_trigger(
                session, version, f"article:{article_id}", {definition.trigger.input: article_id}, registry=registry,
                max_budget=settings.workflow_max_token_budget,
                max_per_day=settings.workflow_triggered_runs_max_per_day, now=now,
                skip_reason=assistant_cap_reason(session, settings, slug, now))
            if fire is not None and fire.status == QUEUED:
                queued += 1
                on_queued()
    return queued


def fire_schedules(session: Session, registry: ToolRegistry, settings: Settings, now: datetime | None = None) -> int:
    """Fire the scheduled workflows that are due; returns how many runs were queued."""
    now = now or datetime.now(UTC)
    fires = fire_due_schedules(
        session, registry, max_budget=settings.workflow_max_token_budget,
        max_per_day=settings.workflow_triggered_runs_max_per_day, now=now,
        skip_reason=lambda slug: assistant_cap_reason(session, settings, slug, now))
    return sum(fire.status == QUEUED for fire in fires)
