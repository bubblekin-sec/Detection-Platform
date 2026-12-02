"""Executing queued runs. The host calls `claim_and_run_next` in a loop from whatever process it has.

Here that is the existing worker; in a host without one, a background thread in the API process is enough to start
(a restart then leaves the run in progress to be failed as stalled). Several runners may share one queue.

Each step is recorded as it starts and as it ends. Every write about a run applies only while the run is still
`running` and still claimed by this runner, so a runner whose run was failed or taken over can't change it.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from workflow_engine import references
from workflow_engine.definitions import WorkflowDefinition
from workflow_engine.registry import ToolContext, ToolError, ToolRegistry
from workflow_engine.store import (
    CANCELLED, FAILED, RUNNING, SUCCEEDED, DefinitionVersion, Run, RunnerAlive, StepResult, claim_next_run,
    close_open_steps, fail_orphaned_runs, fail_stalled_runs,
)
from workflow_engine.validation import pydantic_errors

log = logging.getLogger(__name__)
Clock = Callable[[], datetime]


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class RunnerSettings:
    # Must exceed the longest single step (a model call with its retries); there is no heartbeat inside a step yet.
    stale_after: timedelta = timedelta(minutes=30)
    # Optional: whether a runner id is still running. With it, a run whose runner died is failed by the next runner
    # at once (and can be cancelled), instead of after `stale_after`.
    is_alive: RunnerAlive | None = None


class RunAbandoned(Exception):
    """The run is no longer this runner's to write (failed as stalled, orphaned, or taken over)."""


class StepFailed(Exception):
    pass


def claim_and_run_next(
    session_factory: sessionmaker[Session], registry: ToolRegistry, *, runner_id: str,
    settings: RunnerSettings = RunnerSettings(), clock: Clock = utcnow,
) -> int | None:
    """Claim and execute one queued run. Returns its id, or None when the queue is empty."""
    with session_factory() as session:
        fail_stalled_runs(session, clock(), settings.stale_after)
        if settings.is_alive is not None:
            fail_orphaned_runs(session, clock(), settings.is_alive)
        run_id = claim_next_run(session, runner_id, clock())
    if run_id is None:
        return None
    owner = _Owner(session_factory, run_id, runner_id, clock)
    try:
        _execute(owner, registry)
    except RunAbandoned:
        log.warning("Workflow run %s is no longer ours; stopped", run_id)
        owner.close_steps_if_finished()
    except Exception as error:  # never leave a run stuck in `running` because of a bug
        log.exception("Workflow run %s crashed", run_id)
        owner.finish_unless_closed(f"Internal error ({type(error).__name__}).")
    except BaseException:  # Ctrl+C or SIGTERM mid-run: record it, then let the host stop
        owner.finish_unless_closed("Interrupted: the runner was stopped.")
        raise
    return run_id


@dataclass
class _Owner:
    """Writes about one run, each applied only while this runner still owns it."""

    session_factory: sessionmaker[Session]
    run_id: int
    runner_id: str
    clock: Clock

    def update_run(self, session: Session, **values: Any) -> None:
        changed = session.execute(
            update(Run).where(Run.id == self.run_id, Run.status == RUNNING, Run.claimed_by == self.runner_id)
            .values(**values)
        ).rowcount
        if changed == 0:
            session.rollback()
            raise RunAbandoned

    def before_step(self, step_id: str) -> tuple[str, str] | None:
        """Why the run must stop before `step_id` (status, error), or None to go on. Also records progress."""
        with self.session_factory() as session:
            run = session.get(Run, self.run_id)
            if run.status != RUNNING or run.claimed_by != self.runner_id:
                raise RunAbandoned
            if run.cancel_requested:
                return CANCELLED, f"Cancelled before step '{step_id}'."
            if run.tokens_used >= run.token_budget:
                return FAILED, (
                    f"Token budget spent: {run.tokens_used} of {run.token_budget} tokens used before step '{step_id}'."
                )
            self.update_run(session, current_step=step_id, heartbeat_at=self.clock())
            session.commit()
        return None

    def start_step(self, step_id: str, position: int) -> int:
        with self.session_factory() as session:
            result = StepResult(run_id=self.run_id, step_id=step_id, item_key="", position=position, status=RUNNING,
                                tokens_used=0, started_at=self.clock())
            session.add(result)
            session.commit()
            return result.id

    def end_step(self, result_id: int, status: str, output: Any, error: str | None, tokens: int) -> None:
        with self.session_factory() as session:
            now = self.clock()
            self.update_run(session, tokens_used=Run.tokens_used + tokens, heartbeat_at=now)
            session.execute(
                update(StepResult).where(StepResult.id == result_id)
                .values(status=status, output=output, error=error, tokens_used=tokens, finished_at=now)
            )
            session.commit()

    def finish(self, status: str, error: str | None = None) -> None:
        with self.session_factory() as session:
            now = self.clock()
            self.update_run(session, status=status, finished_at=now, current_step=None, error=error)
            close_open_steps(session, now)
            session.commit()

    def close_steps_if_finished(self) -> None:
        """After losing the run: if it has ended, its step this runner left open is marked failed."""
        with self.session_factory() as session:
            close_open_steps(session, self.clock())
            session.commit()

    def finish_unless_closed(self, error: str) -> None:
        try:
            self.finish(FAILED, error)
        except RunAbandoned:
            pass


def _execute(owner: _Owner, registry: ToolRegistry) -> None:
    with owner.session_factory() as session:
        run = session.get(Run, owner.run_id)
        version = session.get(DefinitionVersion, run.workflow_version_id)
        definition = WorkflowDefinition.model_validate(version.document)
        run_input = dict(run.input or {})
    outputs: dict[str, Any] = {}
    for position, step in enumerate(definition.steps):
        stop = owner.before_step(step.id)
        if stop:
            owner.finish(*stop)
            return
        result_id = owner.start_step(step.id, position)
        context = ToolContext(run_id=owner.run_id, step_id=step.id)
        try:
            output = _run_tool(registry, step.tool, step.input, run_input, outputs, context)
        except StepFailed as failure:
            owner.end_step(result_id, FAILED, None, str(failure), context.tokens_used)
            owner.finish(FAILED, f"Step '{step.id}' failed: {failure}")
            return
        owner.end_step(result_id, SUCCEEDED, output, None, context.tokens_used)
        outputs[step.id] = output
    owner.finish(SUCCEEDED)


def _run_tool(
    registry: ToolRegistry, name: str, wiring: dict[str, Any], run_input: dict[str, Any], outputs: dict[str, Any],
    context: ToolContext,
) -> Any:
    tool = registry.get(name)
    if tool is None:  # validated on save, but tools can be removed from the code after a version was saved
        raise StepFailed(f"tool '{name}' is no longer available")
    given = {field: references.resolve(value, run_input, outputs) for field, value in wiring.items()}
    try:
        tool_input = tool.input_model.model_validate(given)
    except ValidationError as error:
        raise StepFailed("; ".join(pydantic_errors(error, prefix=("input",)))) from None
    try:
        output = tool.run(tool_input, context)
    except ToolError as error:
        raise StepFailed(str(error)) from None
    except Exception as error:
        log.exception("Tool %s raised", name)
        raise StepFailed(f"internal error in tool '{name}' ({type(error).__name__})") from None
    if not isinstance(output, tool.output_model):
        raise StepFailed(f"tool '{name}' returned {type(output).__name__}, not {tool.output_model.__name__}")
    return output.model_dump(mode="json") if isinstance(output, BaseModel) else output
