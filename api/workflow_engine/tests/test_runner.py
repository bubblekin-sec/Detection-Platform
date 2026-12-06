"""Running workflows end to end, on every database in conftest.py."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from workflow_engine.runner import RunnerSettings, claim_and_run_next
from workflow_engine.store import Run, StepResult, queue_run, request_cancel, save_workflow, step_results
from workflow_engine.tests.tools import Nothing, make_registry, workflow
from workflow_engine.validation import validate_run_input, validate_workflow

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
GREET = {"id": "greet", "type": "tool", "tool": "greet", "input": {"name": "$input.who"}}
COUNT = {"id": "count", "type": "tool", "tool": "count_words", "input": {"text": "$steps.greet.output.text"}}


def queue(session_factory, document, run_input=None, registry=None) -> int:
    definition = validate_workflow(document, registry or make_registry())
    with session_factory() as session:
        version, _ = save_workflow(session, definition, "tester", NOW)
        run = queue_run(session, version, validate_run_input(definition, run_input or {"who": "ada"}),
                        started_by="tester", token_budget=definition.limits.token_budget, now=NOW)
        return run.id


def run_next(session_factory, registry=None, **kwargs):
    return claim_and_run_next(session_factory, registry or make_registry(), runner_id="runner-1", clock=lambda: NOW, **kwargs)


def load(session_factory, run_id):
    with session_factory() as session:
        return session.get(Run, run_id), step_results(session, run_id)


def test_a_two_step_workflow_runs_to_success_passing_outputs_along(session_factory):
    run_id = queue(session_factory, workflow(GREET, COUNT))

    assert run_next(session_factory) == run_id
    assert run_next(session_factory) is None

    run, steps = load(session_factory, run_id)
    assert (run.status, run.error, run.current_step, run.claimed_by) == ("succeeded", None, None, "runner-1")
    assert run.started_at == NOW and run.finished_at == NOW
    assert [(s.step_id, s.status, s.output) for s in steps] == [
        ("greet", "succeeded", {"text": "hello ada"}),
        ("count", "succeeded", {"words": 2}),
    ]


def test_a_failing_step_fails_the_run_and_later_steps_never_start(session_factory):
    calls = []
    run_id = queue(session_factory, workflow({"id": "nope", "type": "tool", "tool": "refuse"}, GREET))

    run_next(session_factory, make_registry(calls))

    run, steps = load(session_factory, run_id)
    assert (run.status, run.error) == ("failed", "Step 'nope' failed: Article 7 not found.")
    assert [(s.step_id, s.status, s.error) for s in steps] == [("nope", "failed", "Article 7 not found.")]
    assert calls == []


def test_an_unexpected_tool_error_is_reported_without_its_message(session_factory):
    run_id = queue(session_factory, workflow({"id": "bug", "type": "tool", "tool": "explode"}))

    run_next(session_factory)

    run, _ = load(session_factory, run_id)
    assert run.error == "Step 'bug' failed: internal error in tool 'explode' (RuntimeError)"
    assert "secret" not in run.error


def test_a_tool_removed_after_saving_fails_its_step_clearly(session_factory):
    run_id = queue(session_factory, workflow(GREET, COUNT))
    registry = make_registry()
    registry._tools.pop("count_words")

    run_next(session_factory, registry)

    run, _ = load(session_factory, run_id)
    assert run.error == "Step 'count' failed: tool 'count_words' is no longer available"


def test_a_cancel_request_stops_the_run_before_its_next_step(session_factory):
    calls = []
    registry = make_registry(calls)

    @registry.tool(name="cancel_me", description="", input_model=Nothing, output_model=Nothing)
    def cancel_me(given, context):
        with session_factory() as session:
            request_cancel(session, context.run_id, NOW)
        return Nothing()

    run_id = queue(session_factory, workflow({"id": "first", "type": "tool", "tool": "cancel_me"}, GREET), registry=registry)

    run_next(session_factory, registry)

    run, steps = load(session_factory, run_id)
    assert (run.status, run.error) == ("cancelled", "Cancelled before step 'greet'.")
    assert [s.step_id for s in steps] == ["first"]
    assert calls == []


def test_a_queued_run_is_cancelled_at_once_and_never_claimed(session_factory):
    run_id = queue(session_factory, workflow(GREET))
    with session_factory() as session:
        request_cancel(session, run_id, NOW)

    assert run_next(session_factory) is None
    run, _ = load(session_factory, run_id)
    assert (run.status, run.error) == ("cancelled", "Cancelled before it started.")


def test_tokens_are_counted_and_a_spent_budget_stops_the_run(session_factory):
    spend = {"id": "spend", "type": "tool", "tool": "spend", "input": {"tokens": 600}}
    again = {**spend, "id": "again"}
    third = {**spend, "id": "third"}
    run_id = queue(session_factory, workflow(spend, again, third, token_budget=1000))

    run_next(session_factory)

    run, steps = load(session_factory, run_id)
    assert (run.status, run.tokens_used) == ("failed", 1200)
    assert run.error == "Token budget spent: 1200 of 1000 tokens used before step 'third'."
    assert [(s.step_id, s.tokens_used) for s in steps] == [("spend", 600), ("again", 600)]


def test_a_run_failed_as_stalled_is_not_revived_by_its_slow_runner(session_factory):
    registry = make_registry()

    @registry.tool(name="slow", description="", input_model=Nothing, output_model=Nothing)
    def slow(given, context):
        with session_factory() as session:  # meanwhile another runner gives up on this one
            session.execute(update(Run).where(Run.id == context.run_id).values(status="failed", error="stalled"))
            session.commit()
        return Nothing()

    run_id = queue(session_factory, workflow({"id": "slow", "type": "tool", "tool": "slow"}, GREET), registry=registry)

    run_next(session_factory, registry)

    run, steps = load(session_factory, run_id)
    assert (run.status, run.error) == ("failed", "stalled")
    assert [(s.step_id, s.status, s.error) for s in steps] == [("slow", "failed", "The run ended before this step finished.")]


def test_an_interrupt_inside_a_tool_fails_the_run_and_its_step_then_propagates(session_factory):
    registry = make_registry()

    @registry.tool(name="interrupted", description="", input_model=Nothing, output_model=Nothing)
    def interrupted(given, context):
        raise KeyboardInterrupt

    run_id = queue(session_factory, workflow({"id": "stop", "type": "tool", "tool": "interrupted"}), registry=registry)

    with pytest.raises(KeyboardInterrupt):
        run_next(session_factory, registry)

    run, steps = load(session_factory, run_id)
    assert (run.status, run.error) == ("failed", "Interrupted: the runner was stopped.")
    assert [(s.status, s.error) for s in steps] == [("failed", "The run ended before this step finished.")]


def orphan(session_factory, run_id, runner_id="gone-runner"):
    """A run some other runner claimed and was part-way through when it died (heartbeat still fresh)."""
    with session_factory() as session:
        session.execute(update(Run).where(Run.id == run_id).values(status="running", claimed_by=runner_id, heartbeat_at=NOW))
        session.add(StepResult(run_id=run_id, step_id="greet", item_key="", position=0, status="running",
                               tokens_used=0, started_at=NOW))
        session.commit()


def test_with_a_liveness_check_the_next_runner_fails_an_orphaned_run_at_once(session_factory):
    run_id = queue(session_factory, workflow(GREET))
    orphan(session_factory, run_id)

    run_next(session_factory, settings=RunnerSettings(is_alive=lambda runner: runner == "runner-1"))

    run, steps = load(session_factory, run_id)
    assert (run.status, run.error) == ("failed", "The runner processing this run stopped before finishing. Run it again.")
    assert [s.status for s in steps] == ["failed"]


def test_without_a_liveness_check_an_orphaned_run_waits_for_the_stale_window(session_factory):
    run_id = queue(session_factory, workflow(GREET))
    orphan(session_factory, run_id)

    run_next(session_factory)

    run, _ = load(session_factory, run_id)
    assert run.status == "running"


def test_cancelling_an_orphaned_run_closes_it_at_once_and_a_live_ones_only_asks(session_factory):
    orphaned_id = queue(session_factory, workflow(GREET))
    live_id = queue(session_factory, workflow(GREET))
    orphan(session_factory, orphaned_id, "gone-runner")
    orphan(session_factory, live_id, "busy-runner")
    alive = lambda runner: runner == "busy-runner"  # noqa: E731

    with session_factory() as session:
        orphaned = request_cancel(session, orphaned_id, NOW, alive)
        live = request_cancel(session, live_id, NOW, alive)

    assert (orphaned.status, orphaned.error) == ("cancelled", "Cancelled: the runner processing it had stopped.")
    assert (live.status, live.cancel_requested) == ("running", True)
    assert [s.status for s in load(session_factory, orphaned_id)[1]] == ["failed"]


def test_a_runner_cannot_write_to_a_run_another_runner_now_owns(session_factory):
    registry = make_registry()

    @registry.tool(name="taken", description="", input_model=Nothing, output_model=Nothing)
    def taken(given, context):
        with session_factory() as session:  # e.g. the run was re-queued and claimed by another runner meanwhile
            session.execute(update(Run).where(Run.id == context.run_id).values(claimed_by="runner-2"))
            session.commit()
        return Nothing()

    run_id = queue(session_factory, workflow({"id": "taken", "type": "tool", "tool": "taken"}, GREET), registry=registry)

    run_next(session_factory, registry)

    run, steps = load(session_factory, run_id)
    assert (run.status, run.claimed_by) == ("running", "runner-2")
    assert [(s.step_id, s.status) for s in steps] == [("taken", "running")]


def test_a_run_with_no_progress_is_failed_by_the_next_runner(session_factory):
    run_id = queue(session_factory, workflow(GREET))
    with session_factory() as session:
        session.execute(update(Run).where(Run.id == run_id).values(status="running", heartbeat_at=NOW - timedelta(hours=1)))
        session.add(StepResult(run_id=run_id, step_id="greet", item_key="", position=0, status="running",
                               tokens_used=0, started_at=NOW - timedelta(hours=1)))
        session.commit()

    run_next(session_factory, settings=RunnerSettings(stale_after=timedelta(minutes=30)))

    run, steps = load(session_factory, run_id)
    assert (run.status, run.error) == ("failed", "The runner stopped reporting progress before finishing. Run it again.")
    assert [(s.status, s.error) for s in steps] == [("failed", "The run ended before this step finished.")]



def test_tools_are_found_only_through_the_registrys_get_and_iteration(session_factory):
    """A host may serve tools that are not in `_tools` (this app's saved data queries do, from its database), so the
    engine must look tools up only through `get` and iteration. See PORTING.md; test_agent.py covers agent steps."""
    from workflow_engine.tests.tools import make_serving_registry

    registry = make_serving_registry()
    run_id = queue(session_factory, workflow(GREET, {**COUNT, "id": "served", "tool": "served_count"}), registry=registry)

    run_next(session_factory, registry)

    run, steps = load(session_factory, run_id)
    assert run.status == "succeeded"
    assert [(s.step_id, s.output) for s in steps] == [("greet", {"text": "hello ada"}), ("served", {"words": 2})]
