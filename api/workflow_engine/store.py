"""The engine's tables and the statements that read and write them.

Portable on purpose: generic column types only (text is always Unicode, so SQL Server compares it with the driver's
NVARCHAR parameters without a conversion), JSON never queried by path in SQL, explicit constraint names, and
timestamps from the caller's clock rather than the database's. Tested on PostgreSQL and SQL Server (Azure SQL).
The one database-specific statement is the queue claim in `claim_next_run`.
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import (
    JSON, Boolean, DateTime, ForeignKey, Index, Integer, MetaData, Unicode, UnicodeText, UniqueConstraint,
    func, select, update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from workflow_engine.definitions import SkillDefinition, WorkflowDefinition
from workflow_engine.validation import Invalid

QUEUED, RUNNING, SUCCEEDED, FAILED, CANCELLED = "queued", "running", "succeeded", "failed", "cancelled"
# A run, or a for_each step, in which some items failed and the rest succeeded.
PARTIALLY_SUCCEEDED = "partially_succeeded"
SKIPPED = "skipped"  # a step whose `when` condition did not hold
FINISHED = (SUCCEEDED, PARTIALLY_SUCCEEDED, FAILED, CANCELLED)
# Finished runs that can be run again from their failed steps.
RERUNNABLE = (PARTIALLY_SUCCEEDED, FAILED, CANCELLED)
STALLED = "The runner stopped reporting progress before finishing. Run it again."
ORPHANED = "The runner processing this run stopped before finishing. Run it again."
STEP_INTERRUPTED = "The run ended before this step finished."
# Supplied by the host when it can tell whether a runner id is still running (e.g. from a heartbeat table). Without
# one, a run whose runner died is only failed after `stale_after`.
RunnerAlive = Callable[[str], bool]


class EngineBase(DeclarativeBase):
    # Explicit names: SQL Server otherwise invents random ones, which makes later migrations guesswork.
    metadata = MetaData(naming_convention={
        "pk": "pk_%(table_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    })


Json = JSON(none_as_null=True)


class Definition(EngineBase):
    """A named workflow (or, from slice 2, skill). Its content lives in immutable versions."""

    __tablename__ = "wf_definitions"
    __table_args__ = (UniqueConstraint("kind", "slug"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(Unicode(20))
    slug: Mapped[str] = mapped_column(Unicode(63))
    name: Mapped[str] = mapped_column(Unicode(200))  # of the latest version
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Set while it is archived: out of the library, starting nothing, not saved to; its versions and runs stay.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_by: Mapped[str | None] = mapped_column(Unicode(200), nullable=True)


class DefinitionVersion(EngineBase):
    __tablename__ = "wf_definition_versions"
    __table_args__ = (UniqueConstraint("definition_id", "version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    definition_id: Mapped[int] = mapped_column(ForeignKey("wf_definitions.id"))
    version: Mapped[int] = mapped_column(Integer)
    document: Mapped[dict[str, Any]] = mapped_column(Json)
    author: Mapped[str] = mapped_column(Unicode(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Run(EngineBase):
    __tablename__ = "wf_runs"
    __table_args__ = (Index(None, "status", "id"),)  # the queue claim's scan

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workflow_version_id: Mapped[int] = mapped_column(ForeignKey("wf_definition_versions.id"), index=True)
    input: Mapped[dict[str, Any]] = mapped_column(Json)
    # {skill slug: wf_definition_versions.id} pinned when queued. Nullable only for runs queued before skills existed.
    skill_versions: Mapped[dict[str, int] | None] = mapped_column(Json, nullable=True)
    status: Mapped[str] = mapped_column(Unicode(20))
    started_by: Mapped[str] = mapped_column(Unicode(200))
    claimed_by: Mapped[str | None] = mapped_column(Unicode(200))
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    current_step: Mapped[str | None] = mapped_column(Unicode(63))
    token_budget: Mapped[int] = mapped_column(Integer)
    tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(UnicodeText)
    # The run this one re-runs: its succeeded steps are reused instead of executed again.
    rerun_of: Mapped[int | None] = mapped_column(ForeignKey("wf_runs.id"), nullable=True)


class StepResult(EngineBase):
    __tablename__ = "wf_step_results"
    # item_key is '' outside a for_each: NULLs compare differently in PostgreSQL and SQL Server unique constraints.
    __table_args__ = (UniqueConstraint("run_id", "step_id", "item_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("wf_runs.id"))
    step_id: Mapped[str] = mapped_column(Unicode(63))
    item_key: Mapped[str] = mapped_column(Unicode(200), default="")
    position: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Unicode(20))
    output: Mapped[Any] = mapped_column(Json, nullable=True)  # none until the step succeeds
    error: Mapped[str | None] = mapped_column(UnicodeText)
    tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[str | None] = mapped_column(Unicode(200))  # the model that served a skill step
    # Set when this result was copied from an earlier run (a re-run) instead of executed; it spent no tokens here.
    reused_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # An agent step's turns and tool calls (see agent.py); None for every other step.
    trace: Mapped[Any] = mapped_column(Json, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


TOOL_REQUEST = "tool_request"  # a Draft.kind beside "workflow" and "skill"; a host may add kinds of its own
RUN_REQUEST = "run_request"  # a proposed run of a saved workflow version, which only a person can start


class Draft(EngineBase):
    """What the assistant proposed. A workflow or skill definition (assistant_tools.save_draft) is never runnable and
    never a version: a person opens it in the editor and saving it there creates the version. A tool request
    (`kind` "tool_request", assistant_tools.request_tool) is the specification of a tool nobody has registered: `slug`
    and `name` hold the tool's name, `document` the spec, `base_version` is always NULL, and it never becomes anything
    here; a developer builds the tool in code. A run request (`kind` "run_request", assistant_tools.propose_run) is a
    proposed run of a saved workflow: `slug` names the workflow, `base_version` the version to run, and `document`
    holds `{kind, workflow, version, input}`; it queues nothing, and only a person starts the run. A host may store
    drafts of its own kinds here too; the engine never interprets them (PORTING.md, "Assistant tools")."""

    __tablename__ = "wf_drafts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(Unicode(20))
    slug: Mapped[str] = mapped_column(Unicode(63))
    name: Mapped[str] = mapped_column(Unicode(200))
    document: Mapped[dict[str, Any]] = mapped_column(Json)  # valid when it was saved
    note: Mapped[str] = mapped_column(Unicode(500), default="")  # what the assistant says it changed, for the editor
    author: Mapped[str] = mapped_column(Unicode(200))  # whom the assistant worked for
    # The latest saved version of this kind and slug when the draft was made (None: new to the library). Saving the
    # draft replaces the whole document, so a later version than this one would lose its changes.
    base_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # The run whose agent step saved it, when it came from one; a host's own chatbot leaves it empty.
    run_id: Mapped[int | None] = mapped_column(ForeignKey("wf_runs.id"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TriggerFire(EngineBase):
    """One firing of a workflow's trigger (triggers.py): a new article, or a scheduled day. The unique key makes firing
    idempotent across runners and processes: the same article or day never queues a workflow twice, even after a new
    version is saved. Fires past the daily cap, or refused, are kept too, so they are not fired again either."""

    __tablename__ = "wf_trigger_fires"
    __table_args__ = (UniqueConstraint("definition_id", "fire_key"), Index(None, "definition_id", "fired_at"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    definition_id: Mapped[int] = mapped_column(ForeignKey("wf_definitions.id"))
    trigger_type: Mapped[str] = mapped_column(Unicode(20))  # new_article or schedule
    fire_key: Mapped[str] = mapped_column(Unicode(200))  # "article:<id>", "schedule:<YYYY-MM-DD>[T<HH:MM>]"
    status: Mapped[str] = mapped_column(Unicode(20))  # queued, deferred (over the daily cap) or skipped
    # The run it queued. Not unique: SQL Server lets a unique column hold only one NULL.
    run_id: Mapped[int | None] = mapped_column(ForeignKey("wf_runs.id"), nullable=True, index=True)
    detail: Mapped[str | None] = mapped_column(UnicodeText)  # why it was deferred or skipped
    fired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class VersionConflict(Exception):
    """Someone else saved the same definition at the same moment. Saving again is safe."""


def save_workflow(session: Session, definition: WorkflowDefinition, author: str, now: datetime) -> tuple[DefinitionVersion, bool]:
    """Store a new version, or return the latest one unchanged (created=False) when the document is identical."""
    return save_definition(session, definition, author, now)


def save_skill(session: Session, skill: SkillDefinition, author: str, now: datetime) -> tuple[DefinitionVersion, bool]:
    return save_definition(session, skill, author, now)


def save_definition(
    session: Session, definition: WorkflowDefinition | SkillDefinition, author: str, now: datetime
) -> tuple[DefinitionVersion, bool]:
    """Store a validated definition as its next version, or return the latest one when the document is identical."""
    document, kind = definition.document(), definition.kind
    row = find_definition(session, kind, definition.slug)
    if row is not None and row.archived_at is not None:
        raise Invalid([archived_slug(kind)])
    latest = latest_version(session, kind, definition.slug) if row else None
    if latest is not None and latest.document == document:
        return latest, False
    try:
        if row is None:
            row = Definition(kind=kind, slug=definition.slug, name=definition.name, created_at=now)
            session.add(row)
            session.flush()
        row.name = definition.name
        version = DefinitionVersion(
            definition_id=row.id, version=(latest.version + 1) if latest else 1, document=document, author=author,
            created_at=now,
        )
        session.add(version)
        session.commit()
    except IntegrityError as error:
        session.rollback()
        # Only a collision on the version or slug is a concurrent save; anything else is a bug and must surface.
        if not any(name in str(error.orig) for name in _SAVE_COLLISIONS):
            raise
        raise VersionConflict(f"'{definition.slug}' was saved by someone else at the same time. Save again.") from None
    return version, True


_SAVE_COLLISIONS = ("uq_wf_definition_versions_definition_id_version", "uq_wf_definitions_kind_slug")


def latest_version(session: Session, kind: str, slug: str) -> DefinitionVersion | None:
    return session.scalars(
        select(DefinitionVersion).join(Definition, Definition.id == DefinitionVersion.definition_id)
        .where(Definition.kind == kind, Definition.slug == slug)
        .order_by(DefinitionVersion.version.desc()).limit(1)
    ).first()


def definition_versions(session: Session, kind: str, slug: str) -> list[DefinitionVersion]:
    """Every saved version of a definition, newest first; empty for an unknown slug."""
    return list(session.scalars(
        select(DefinitionVersion).join(Definition, Definition.id == DefinitionVersion.definition_id)
        .where(Definition.kind == kind, Definition.slug == slug)
        .order_by(DefinitionVersion.version.desc())
    ))


def definition_version(session: Session, kind: str, slug: str, version: int) -> DefinitionVersion | None:
    """One saved version of a definition. Versions never change, so it is the document as it was saved."""
    return session.scalars(
        select(DefinitionVersion).join(Definition, Definition.id == DefinitionVersion.definition_id)
        .where(Definition.kind == kind, Definition.slug == slug, DefinitionVersion.version == version)
    ).first()


def find_definition(session: Session, kind: str, slug: str) -> Definition | None:
    return session.scalars(select(Definition).where(Definition.kind == kind, Definition.slug == slug)).first()


def is_archived(session: Session, kind: str, slug: str) -> bool:
    row = find_definition(session, kind, slug)
    return row is not None and row.archived_at is not None


def archived_slug(kind: str) -> str:
    """Why a document can't be saved under an archived definition's slug."""
    return f"slug: an archived {kind} has this slug. Restore it to change it, or choose another slug."


def latest_definitions(session: Session, kind: str, *, archived: bool = False) -> list[tuple[Definition, DefinitionVersion]]:
    """Every definition of a kind with its latest version, by slug: those in use, or the archived ones instead."""
    latest = (select(DefinitionVersion.definition_id, func.max(DefinitionVersion.version).label("version"))
              .group_by(DefinitionVersion.definition_id).subquery())
    rows = session.execute(
        select(Definition, DefinitionVersion)
        .join(DefinitionVersion, DefinitionVersion.definition_id == Definition.id)
        .join(latest, (latest.c.definition_id == DefinitionVersion.definition_id)
              & (latest.c.version == DefinitionVersion.version))
        .where(Definition.kind == kind, Definition.archived_at.is_not(None) if archived else Definition.archived_at.is_(None))
        .order_by(Definition.slug)
    ).all()
    return [(definition, version) for definition, version in rows]


class StillUsed(Exception):
    """A skill can't be archived while a workflow in use calls it."""

    def __init__(self, workflows: list[str]):
        super().__init__(f"used by {', '.join(workflows)}")
        self.workflows = workflows


def archive_definition(session: Session, kind: str, slug: str, *, by: str, now: datetime) -> Definition:
    """Take a workflow or skill out of use. An archived workflow's trigger stops and no new run of it can be queued
    (runs already queued or running carry on); an archived skill can't be used by a saved or started workflow, so
    StillUsed while one in use calls it. Nothing is deleted. LookupError for an unknown slug; already archived is
    left as it was."""
    row = find_definition(session, kind, slug)
    if row is None:
        raise LookupError(f"{kind} '{slug}' not found")
    if row.archived_at is None:
        if kind == "skill":
            users = [workflow.slug for workflow, version in latest_definitions(session, "workflow")
                     if slug in _skills_named(version.document)]
            if users:
                raise StillUsed(users)
        row.archived_at, row.archived_by = now, by
        session.commit()
    return row


def restore_definition(session: Session, kind: str, slug: str) -> Definition:
    """Put an archived definition back in use as it was, its trigger included. LookupError for an unknown slug."""
    row = find_definition(session, kind, slug)
    if row is None:
        raise LookupError(f"{kind} '{slug}' not found")
    row.archived_at = row.archived_by = None
    session.commit()
    return row


def _skills_named(document: dict[str, Any]) -> set[str]:
    """The skills a stored workflow calls, read from the JSON so one saved in an older format counts too."""
    steps = [step for step in document.get("steps") or [] if isinstance(step, dict)]
    steps += [sub for step in steps for sub in step.get("steps") or [] if isinstance(sub, dict)]
    return {step["skill"] for step in steps if isinstance(step.get("skill"), str)}


def latest_skill(session: Session, slug: str) -> SkillDefinition | None:
    """The latest saved version of a skill (the lookup `validate_workflow` needs); None when it is archived."""
    if is_archived(session, "skill", slug):
        return None
    version = latest_version(session, "skill", slug)
    return SkillDefinition.model_validate(version.document) if version else None


class SkillMissing(Exception):
    """A workflow names a skill that no longer exists (skills can't be deleted, so this means a corrupt store)."""


def queue_run(
    session: Session, version: DefinitionVersion, run_input: dict[str, Any], *, started_by: str, token_budget: int,
    now: datetime,
) -> Run:
    """Queue a run pinned to `version` and to the latest version of every skill it uses. Validate the input first
    (validation.validate_run_input), or use triggers.queue_checked_run, which also checks the version still fits."""
    run = new_run(session, version, run_input, started_by=started_by, token_budget=token_budget, now=now)
    session.commit()
    return run


def new_run(
    session: Session, version: DefinitionVersion, run_input: dict[str, Any], *, started_by: str, token_budget: int,
    now: datetime,
) -> Run:
    """`queue_run` without the commit, for a caller that writes something else in the same transaction."""
    pinned = {}
    for slug in WorkflowDefinition.model_validate(version.document).skills():
        skill_version = latest_version(session, "skill", slug)
        if skill_version is None:
            raise SkillMissing(f"skill '{slug}' not found")
        pinned[slug] = skill_version.id
    run = Run(
        workflow_version_id=version.id, input=run_input, status=QUEUED, started_by=started_by, queued_at=now,
        token_budget=token_budget, tokens_used=0, cancel_requested=False, skill_versions=pinned,
    )
    session.add(run)
    session.flush()
    return run


class NotRerunnable(Exception):
    pass


def queue_rerun(session: Session, run_id: int, *, started_by: str, token_budget: int, now: datetime) -> Run:
    """Queue a run of the same workflow version, input and skill versions as a finished run that failed, was
    cancelled or partially succeeded. Steps (and for_each items) that succeeded there are reused, not executed again.
    It gets a fresh `token_budget`. A run is re-run at most once: after that, re-run the re-run, which knows what the
    first retry finished (otherwise a second retry would repeat work, and any spending, the first one already did)."""
    source = session.get(Run, run_id)
    if source is None:
        raise LookupError(f"run {run_id} not found")
    if source.status not in RERUNNABLE:
        raise NotRerunnable(f"run {run_id} is {source.status}; only failed, cancelled or partially succeeded runs can be "
                            "run again from their failed steps")
    if session.scalar(
        select(Definition.archived_at).join(DefinitionVersion, DefinitionVersion.definition_id == Definition.id)
        .where(DefinitionVersion.id == source.workflow_version_id)
    ) is not None:
        raise NotRerunnable(f"run {run_id} is of an archived workflow; restore it to run it again")
    archived = [slug for slug in sorted(source.skill_versions or {}) if is_archived(session, "skill", slug)]
    if archived:
        raise NotRerunnable(f"run {run_id} uses an archived skill ({', '.join(archived)}); restore it to run it again")
    newer = session.scalar(select(Run.id).where(Run.rerun_of == run_id).order_by(Run.id.desc()).limit(1))
    if newer is not None:
        raise NotRerunnable(f"run {run_id} was already re-run as run {newer}; re-run that one instead")
    run = Run(
        workflow_version_id=source.workflow_version_id, input=source.input, status=QUEUED, started_by=started_by,
        queued_at=now, token_budget=token_budget, tokens_used=0, cancel_requested=False,
        skill_versions=source.skill_versions, rerun_of=source.id,
    )
    session.add(run)
    session.commit()
    return run


def claim_next_run(session: Session, runner_id: str, now: datetime) -> int | None:
    """Claim the oldest queued run and commit at once, so no lock is held while it executes.

    Two runners never claim the same run: the row is locked and other runners skip locked rows. SQLAlchemy renders
    `skip_locked` only for PostgreSQL (and silently drops it for SQL Server), hence the explicit SQL Server hint.
    """
    run = lock_next_queued(session)
    if run is None:
        session.rollback()
        return None
    run.status, run.claimed_by, run.started_at, run.heartbeat_at = RUNNING, runner_id, now, now
    session.commit()
    return run.id


def lock_next_queued(session: Session) -> Run | None:
    """Select and lock the oldest queued run that no other transaction has locked (the first half of a claim)."""
    return session.scalars(
        select(Run).where(Run.status == QUEUED).order_by(Run.id).limit(1)
        .with_for_update(skip_locked=True)
        .with_hint(Run, "WITH (UPDLOCK, ROWLOCK, READPAST)", dialect_name="mssql")
    ).first()


def fail_stalled_runs(session: Session, now: datetime, stale_after: timedelta) -> int:
    """Fail running runs with no progress for `stale_after` (the runner was killed or restarted)."""
    failed = session.execute(
        update(Run).where(Run.status == RUNNING, Run.heartbeat_at < now - stale_after)
        .values(status=FAILED, finished_at=now, error=STALLED)
    ).rowcount
    close_open_steps(session, now)
    session.commit()
    return failed


def fail_orphaned_runs(session: Session, now: datetime, is_alive: RunnerAlive) -> int:
    """Fail running runs whose runner the host reports as gone, without waiting for `stale_after`."""
    failed = 0
    for run_id, runner_id in session.execute(select(Run.id, Run.claimed_by).where(Run.status == RUNNING)).all():
        if runner_id is not None and not is_alive(runner_id):
            failed += session.execute(
                update(Run).where(Run.id == run_id, Run.status == RUNNING, Run.claimed_by == runner_id)
                .values(status=FAILED, finished_at=now, error=ORPHANED)
            ).rowcount
    close_open_steps(session, now)
    session.commit()
    return failed


def request_cancel(session: Session, run_id: int, now: datetime, is_alive: RunnerAlive | None = None) -> Run | None:
    """Cancel a queued run at once, and a running one whose runner is gone (per `is_alive`). Ask any other running
    run to stop before its next step: a request during its last step is too late, and it ends `succeeded`.
    Finished runs are unchanged."""
    # Conditional updates rather than read-then-write: atomic against a runner claiming the run at the same moment.
    cancelled = session.execute(
        update(Run).where(Run.id == run_id, Run.status == QUEUED)
        .values(status=CANCELLED, finished_at=now, error="Cancelled before it started.")
    ).rowcount
    if not cancelled:
        runner_id = session.scalar(select(Run.claimed_by).where(Run.id == run_id, Run.status == RUNNING))
        if runner_id is not None and is_alive is not None and not is_alive(runner_id):
            session.execute(
                update(Run).where(Run.id == run_id, Run.status == RUNNING, Run.claimed_by == runner_id)
                .values(status=CANCELLED, finished_at=now, cancel_requested=True,
                        error="Cancelled: the runner processing it had stopped.")
            )
            close_open_steps(session, now)
        else:
            session.execute(update(Run).where(Run.id == run_id, Run.status == RUNNING).values(cancel_requested=True))
    session.commit()
    return session.get(Run, run_id, populate_existing=True)


def close_open_steps(session: Session, now: datetime) -> None:
    """Mark steps still `running` in runs that are no longer running as failed (the run ended around them)."""
    session.execute(
        update(StepResult)
        .where(StepResult.status == RUNNING, StepResult.run_id.in_(select(Run.id).where(Run.status != RUNNING)))
        .values(status=FAILED, finished_at=now, error=STEP_INTERRUPTED)
        .execution_options(synchronize_session=False)
    )


def step_results(session: Session, run_id: int) -> list[StepResult]:
    return list(session.scalars(select(StepResult).where(StepResult.run_id == run_id).order_by(StepResult.position, StepResult.id)))


def add_draft(
    session: Session, definition: WorkflowDefinition | SkillDefinition, author: str, now: datetime, *, note: str = "",
    run_id: int | None = None,
) -> Draft:
    """Store a validated definition as a draft, with the latest saved version it would replace. Saving a version is
    never part of this."""
    base = latest_version(session, definition.kind, definition.slug)
    draft = Draft(kind=definition.kind, slug=definition.slug, name=definition.name, document=definition.document(),
                  note=note, author=author, base_version=base.version if base else None, run_id=run_id,
                  created_at=now)
    session.add(draft)
    session.commit()
    return draft


def add_tool_request(
    session: Session, name: str, document: dict[str, Any], author: str, now: datetime, *, note: str = "",
    run_id: int | None = None,
) -> Draft:
    """Store the specification of a requested tool. It registers nothing."""
    draft = Draft(kind=TOOL_REQUEST, slug=name, name=name, document=document, note=note, author=author,
                  base_version=None, run_id=run_id, created_at=now)
    session.add(draft)
    session.commit()
    return draft


def add_run_request(
    session: Session, version: DefinitionVersion, slug: str, name: str, run_input: dict[str, Any], author: str,
    now: datetime, *, note: str = "", run_id: int | None = None,
) -> Draft:
    """Store a proposed run: the workflow `slug`, the version to run (`base_version`) and its checked input. It
    queues nothing; a person starts it through the host's normal run route."""
    draft = Draft(kind=RUN_REQUEST, slug=slug, name=name, note=note, author=author, base_version=version.version,
                  run_id=run_id, created_at=now,
                  document={"kind": RUN_REQUEST, "workflow": slug, "version": version.version, "input": run_input})
    session.add(draft)
    session.commit()
    return draft


def get_draft(session: Session, draft_id: int) -> Draft | None:
    return session.get(Draft, draft_id)


def drafts_for_run(session: Session, run_id: int) -> list[Draft]:
    return list(session.scalars(select(Draft).where(Draft.run_id == run_id).order_by(Draft.id)))
