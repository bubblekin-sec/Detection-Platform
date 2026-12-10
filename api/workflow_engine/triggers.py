"""Queueing runs with checks, and firing workflow triggers (format: definitions.Trigger).

The engine decides what a fire does; the host decides when one happens:
  new_article  the host calls `fire_trigger` for each workflow in `triggered_workflows(session, "new_article")` when it
               stores an article that passes its priority gate, with the key "article:<id>";
  schedule     the host calls `fire_due_schedules` regularly (here: every worker pass), which fires each scheduled
               workflow at or after each of its `daily_at` times (UTC) on its `days`.
Only the latest version of a workflow is triggered. A fire is recorded in wf_trigger_fires whatever its outcome, under
a key unique per workflow, so it never happens twice. Fires are capped per workflow per UTC day (`max_per_day`, the
host's setting; 0 turns triggers off); fires past the cap are recorded `deferred` and not retried.
"""

import logging
import sys
from collections.abc import Callable
from datetime import UTC, datetime, time
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from workflow_engine.definitions import WorkflowDefinition
from workflow_engine.registry import ToolRegistry
from workflow_engine.store import (
    QUEUED, Definition, DefinitionVersion, Run, SkillMissing, TriggerFire, latest_skill, new_run,
)
from workflow_engine.validation import Caps, Invalid, validate_run_input, validate_workflow

log = logging.getLogger(__name__)
DEFERRED, SKIPPED = "deferred", "skipped"
TRIGGER_STARTER = "trigger"  # wf_runs.started_by of a triggered run; its fire says which trigger and why
# A queued version is checked against current skills and tools only: platform limits were checked when it was saved,
# and its budget is clamped to the current maximum instead.
_NO_LIMITS = Caps(max_token_budget=sys.maxsize, max_steps=sys.maxsize, max_items=sys.maxsize)


class NoLongerFits(Invalid):
    """The version validated when saved but not against today's skills or tools (a skill gained a required input, a
    tool was removed). Saving a corrected version fixes it."""


def check_runnable(
    session: Session, version: DefinitionVersion, given: Any, registry: ToolRegistry,
) -> tuple[WorkflowDefinition, dict[str, Any]]:
    """The checks a run of `version` with `given` input must pass to be queued, without queuing it: Invalid when the
    input doesn't fit, NoLongerFits when the version doesn't fit the current skills or tools. Returns the definition
    and the input as it would be stored. queue_checked_run uses it, and so does the assistant's propose_run."""
    definition = WorkflowDefinition.model_validate(version.document)
    run_input = validate_run_input(definition, given)
    stale = stale_reasons(session, version, registry)
    if stale:
        raise NoLongerFits(stale)
    return definition, run_input


def stale_reasons(session: Session, version: DefinitionVersion, registry: ToolRegistry) -> list[str]:
    """Why `version` no longer fits today's skills and tools (empty when it does): check_runnable's second check, on
    its own, so a caller whose input was refused can report both at once."""
    try:
        validate_workflow(version.document, registry, _NO_LIMITS, skills=lambda slug: latest_skill(session, slug))
    except Invalid as invalid:
        return list(invalid.errors)
    return []


def queue_checked_run(
    session: Session, version: DefinitionVersion, given: Any, registry: ToolRegistry, *, max_budget: int,
    started_by: str, now: datetime, commit: bool = True,
) -> Run:
    """Queue a run of `version`: Invalid when `given` doesn't fit its inputs, NoLongerFits when the version doesn't fit
    the current skills or tools, SkillMissing when a skill is gone. The budget is the definition's, clamped to
    `max_budget`. Every way of starting a run goes through here, so a run never starts from a version that would fail
    part way."""
    definition, run_input = check_runnable(session, version, given, registry)
    run = new_run(session, version, run_input, started_by=started_by,
                  token_budget=min(definition.limits.token_budget, max_budget), now=now)
    if commit:
        session.commit()
    return run


def triggered_workflows(session: Session, trigger_type: str) -> list[tuple[str, DefinitionVersion, WorkflowDefinition]]:
    """(slug, latest version, definition) of every workflow whose latest version has this trigger type, by slug.
    Triggers are read from the documents in Python: JSON is never queried by path in SQL. A stored document that no
    longer parses is logged and left out, so it can't stop the others."""
    latest = (select(DefinitionVersion.definition_id, func.max(DefinitionVersion.version).label("version"))
              .group_by(DefinitionVersion.definition_id).subquery())
    rows = session.execute(
        select(Definition.slug, DefinitionVersion)
        .join(DefinitionVersion, DefinitionVersion.definition_id == Definition.id)
        .join(latest, (latest.c.definition_id == DefinitionVersion.definition_id)
              & (latest.c.version == DefinitionVersion.version))
        .where(Definition.kind == "workflow").order_by(Definition.slug)
    ).all()
    found = []
    for slug, version in rows:
        if (version.document.get("trigger") or {}).get("type") != trigger_type:
            continue
        try:
            found.append((slug, version, WorkflowDefinition.model_validate(version.document)))
        except ValidationError:
            log.warning("Workflow '%s' v%s no longer parses; its trigger is ignored", slug, version.version)
    return found


def fire_trigger(
    session: Session, version: DefinitionVersion, fire_key: str, run_input: dict[str, Any], *,
    registry: ToolRegistry, max_budget: int, max_per_day: int, now: datetime, skip_reason: str | None = None,
) -> TriggerFire | None:
    """Fire `version`'s trigger once for `fire_key`: queue a run, or record why not (`deferred` past the daily cap,
    `skipped` when the run can't start or the host refuses it with `skip_reason`). None when this key already fired
    for the workflow, or `max_per_day` is 0. Commits."""
    if max_per_day <= 0 or _fired(session, version.definition_id, fire_key):
        return None
    trigger_type = version.document.get("trigger", {}).get("type", "manual")
    # Lock the workflow's row so concurrent fires for it count the cap and check the key one at a time.
    session.scalars(
        select(Definition).where(Definition.id == version.definition_id)
        .with_for_update().with_hint(Definition, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
    ).one()
    if _fired(session, version.definition_id, fire_key):  # again, now that concurrent fires wait for us
        session.rollback()
        return None
    fire = TriggerFire(definition_id=version.definition_id, trigger_type=trigger_type, fire_key=fire_key,
                       fired_at=now)
    midnight = datetime.combine(now.astimezone(UTC).date(), time(), tzinfo=UTC)
    fired_today = session.scalar(select(func.count()).select_from(TriggerFire).where(
        TriggerFire.definition_id == version.definition_id, TriggerFire.status == QUEUED,
        TriggerFire.fired_at >= midnight)) or 0
    if skip_reason is not None:
        fire.status, fire.detail = SKIPPED, skip_reason
    elif fired_today >= max_per_day:
        fire.status, fire.detail = DEFERRED, f"This workflow's {max_per_day} triggered runs for today are used up."
    else:
        try:
            run = queue_checked_run(session, version, run_input, registry, max_budget=max_budget,
                                    started_by=TRIGGER_STARTER, now=now, commit=False)
            fire.status, fire.run_id = QUEUED, run.id
        except Invalid as invalid:
            session.rollback()
            return _record_skip(session, fire, version, "The run could not start: " + "; ".join(invalid.errors))
        except SkillMissing as missing:
            session.rollback()
            return _record_skip(session, fire, version, f"The run could not start: {missing}.")
    session.add(fire)
    try:
        session.commit()
    except IntegrityError:  # fired by another process in between (only possible without the lock, e.g. a new row)
        session.rollback()
        return None
    return fire


def _fired(session: Session, definition_id: int, fire_key: str) -> bool:
    return session.scalar(select(TriggerFire.id).where(TriggerFire.definition_id == definition_id,
                                                       TriggerFire.fire_key == fire_key)) is not None


def _record_skip(session: Session, fire: TriggerFire, version: DefinitionVersion, detail: str) -> TriggerFire | None:
    """After a rollback released the lock: record the skip, unless another process fired the key meanwhile."""
    fire.status, fire.detail, fire.run_id = SKIPPED, detail, None
    session.add(fire)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        return None
    return fire


def fire_due_schedules(
    session: Session, registry: ToolRegistry, *, max_budget: int, max_per_day: int, now: datetime,
    skip_reason: Callable[[str], str | None] = lambda slug: None,
) -> list[TriggerFire]:
    """Fire every scheduled workflow that runs today (UTC) and has a time that has passed, once per time: a workflow
    with one time fires once a day (key `schedule:<date>`), one with several once per time (`schedule:<date>T<HH:MM>`),
    the latest time that has passed only, so earlier ones missed while the runner was down are not made up. Cheap
    enough to call every few seconds: one query for the latest versions, one per due workflow."""
    utc = now.astimezone(UTC)
    clock = utc.strftime("%H:%M")
    fired = []
    for slug, version, definition in triggered_workflows(session, "schedule"):
        trigger = definition.trigger
        passed = [time for time in trigger.daily_at if time <= clock]
        if not trigger.runs_on(utc.weekday()) or not passed:
            continue
        key = f"schedule:{utc.date().isoformat()}"
        if len(trigger.daily_at) > 1:
            key += f"T{passed[-1]}"
        try:  # one workflow's problem must not stop the others' schedules
            fire = fire_trigger(session, version, key, trigger.input,
                                registry=registry, max_budget=max_budget, max_per_day=max_per_day, now=now,
                                skip_reason=skip_reason(slug))
        except Exception:
            session.rollback()
            log.exception("Could not fire the schedule of workflow '%s'", slug)
            continue
        if fire is not None:
            fired.append(fire)
    return fired


def run_trigger(session: Session, run_id: int) -> TriggerFire | None:
    """The fire that queued a run, if a trigger queued it."""
    return session.scalars(select(TriggerFire).where(TriggerFire.run_id == run_id)).first()


def recent_fires(session: Session, slug: str, *, started: bool | None = None, limit: int = 20) -> list[TriggerFire]:
    """A workflow's latest fires, newest first: all of them, those that queued a run (`started`), or those that were
    deferred or skipped and so left no run to look at (`started=False`)."""
    query = (select(TriggerFire).join(Definition, Definition.id == TriggerFire.definition_id)
             .where(Definition.kind == "workflow", Definition.slug == slug))
    if started is not None:
        query = query.where(TriggerFire.status == QUEUED if started else TriggerFire.status != QUEUED)
    return list(session.scalars(query.order_by(TriggerFire.id.desc()).limit(limit)))
