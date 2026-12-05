"""Triggered runs (new article, schedule): idempotent per fire key, capped per workflow per day, on every database."""

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from workflow_engine.store import QUEUED, DefinitionVersion, Run, TriggerFire, save_workflow
from workflow_engine.tests.tools import make_registry, workflow
from workflow_engine.triggers import DEFERRED, SKIPPED, fire_due_schedules, fire_trigger, triggered_workflows
from workflow_engine.validation import validate_workflow

NOW = datetime(2026, 12, 4, 7, 0, tzinfo=UTC)
GREET = {"id": "greet", "type": "tool", "tool": "greet", "input": {"name": "hello"}}
ON_ARTICLE = {"type": "new_article", "input": "article_id"}
ARTICLE_INPUTS = [{"name": "article_id", "type": "integer"}]


def save(session_factory, trigger, *, slug="greeting", inputs=None, registry=None):
    document = workflow(GREET, inputs=ARTICLE_INPUTS if inputs is None else inputs)
    document |= {"slug": slug, "trigger": trigger}
    with session_factory() as session:
        return save_workflow(session, validate_workflow(document, registry or make_registry()), "tester", NOW)[0]


def fire(session_factory, version, key, run_input, *, max_per_day=10, now=NOW, registry=None, skip_reason=None):
    with session_factory() as session:
        return fire_trigger(session, version, key, run_input, registry=registry or make_registry(), max_budget=500,
                            max_per_day=max_per_day, now=now, skip_reason=skip_reason)


def runs(session_factory) -> list[Run]:
    with session_factory() as session:
        return list(session.scalars(select(Run).order_by(Run.id)))


def fires(session_factory) -> list[TriggerFire]:
    with session_factory() as session:
        return list(session.scalars(select(TriggerFire).order_by(TriggerFire.id)))


def test_a_fire_queues_one_run_and_the_same_key_never_queues_another(session_factory):
    version = save(session_factory, ON_ARTICLE)

    first = fire(session_factory, version, "article:7", {"article_id": 7})
    again = fire(session_factory, version, "article:7", {"article_id": 7})

    assert again is None
    [run] = runs(session_factory)
    assert (run.status, run.input, run.started_by, run.token_budget) == (QUEUED, {"article_id": 7}, "trigger", 500)
    assert (first.status, first.run_id, first.trigger_type, first.fire_key) == (QUEUED, run.id, "new_article", "article:7")


def test_fires_past_the_daily_cap_are_deferred_and_the_cap_resets_at_midnight_utc(session_factory):
    version = save(session_factory, ON_ARTICLE)

    outcomes = [fire(session_factory, version, f"article:{n}", {"article_id": n}, max_per_day=2).status for n in (1, 2, 3)]
    tomorrow = fire(session_factory, version, "article:4", {"article_id": 4}, max_per_day=2, now=NOW + timedelta(days=1))

    assert outcomes == [QUEUED, QUEUED, DEFERRED]
    assert fires(session_factory)[2].detail == "This workflow's 2 triggered runs for today are used up."
    assert tomorrow.status == QUEUED
    assert len(runs(session_factory)) == 3


def test_a_cap_of_zero_fires_nothing_and_records_nothing(session_factory):
    version = save(session_factory, ON_ARTICLE)

    assert fire(session_factory, version, "article:1", {"article_id": 1}, max_per_day=0) is None
    assert fires(session_factory) == [] and runs(session_factory) == []


def test_a_version_that_no_longer_fits_its_tools_or_a_host_refusal_is_skipped_with_the_reason(session_factory):
    version = save(session_factory, ON_ARTICLE)
    without_greet = make_registry()
    without_greet._tools.pop("greet")

    gone = fire(session_factory, version, "article:1", {"article_id": 1}, registry=without_greet)
    refused = fire(session_factory, version, "article:2", {"article_id": 2}, skip_reason="Not today.")

    assert gone.status == SKIPPED and "steps.0.tool: unknown tool 'greet'" in gone.detail
    assert (refused.status, refused.detail) == (SKIPPED, "Not today.")
    assert runs(session_factory) == []


def test_only_the_latest_version_s_trigger_is_live(session_factory):
    save(session_factory, ON_ARTICLE)
    save(session_factory, ON_ARTICLE, slug="other")
    save(session_factory, {"type": "manual"}, slug="other")

    with session_factory() as session:
        live = triggered_workflows(session, "new_article")

    assert [(slug, version.version) for slug, version, _ in live] == [("greeting", 1)]


def test_a_schedule_fires_once_a_day_at_or_after_its_time(session_factory):
    save(session_factory, {"type": "schedule", "daily_at": "06:30", "input": {"who": "ada"}},
         inputs=[{"name": "who", "type": "string"}])

    def due(now):
        with session_factory() as session:
            return fire_due_schedules(session, make_registry(), max_budget=500, max_per_day=10, now=now)

    assert due(NOW.replace(hour=6, minute=29)) == []
    [fired] = due(NOW.replace(hour=6, minute=30))
    assert due(NOW.replace(hour=23)) == []
    [next_day] = due(NOW + timedelta(days=1))

    assert (fired.fire_key, next_day.fire_key) == ("schedule:2026-12-04", "schedule:2026-12-05")
    assert [run.input for run in runs(session_factory)] == [{"who": "ada"}, {"who": "ada"}]


def _together(session_factory, version, keys, max_per_day):
    """Fire `keys` from as many threads at once, each with its own session, as concurrent fetches or runners would."""
    start = threading.Barrier(len(keys))

    def one(key):
        start.wait()
        return fire(session_factory, version, key, {"article_id": 1}, max_per_day=max_per_day)

    with ThreadPoolExecutor(len(keys)) as pool:
        return list(pool.map(one, keys))


def test_concurrent_fires_never_pass_the_cap_or_queue_one_key_twice(session_factory):
    version = save(session_factory, ON_ARTICLE)

    _together(session_factory, version, [f"article:{n}" for n in range(6)], max_per_day=2)
    assert sorted(fire.status for fire in fires(session_factory)) == [DEFERRED] * 4 + [QUEUED] * 2
    assert len(runs(session_factory)) == 2

    same = _together(session_factory, version, ["article:99"] * 4, max_per_day=50)
    assert sum(fire is not None for fire in same) == 1
    assert [fire.fire_key for fire in fires(session_factory)].count("article:99") == 1
    assert len(runs(session_factory)) == 3


def test_a_trigger_without_a_type_is_still_manual(session_factory):
    version = save(session_factory, {})
    assert version.document["trigger"] == {"type": "manual"}


def test_a_stored_schedule_that_no_longer_parses_does_not_stop_the_others(session_factory):
    save(session_factory, {"type": "schedule", "daily_at": "06:30", "input": {"who": "ada"}},
         inputs=[{"name": "who", "type": "string"}])
    broken = save(session_factory, {"type": "schedule", "daily_at": "06:30", "input": {"who": "bob"}}, slug="broken",
                  inputs=[{"name": "who", "type": "string"}])
    with session_factory() as session:
        row = session.get(DefinitionVersion, broken.id)
        row.document = {**row.document, "steps": "not a list"}
        session.commit()

    with session_factory() as session:
        fired = fire_due_schedules(session, make_registry(), max_budget=500, max_per_day=10, now=NOW)

    assert [fire.fire_key for fire in fired] == ["schedule:2026-12-04"]
    assert [run.input for run in runs(session_factory)] == [{"who": "ada"}]
