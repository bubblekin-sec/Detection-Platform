"""Storage behaviour that differs between databases, checked on every database in conftest.py."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from workflow_engine import store
from workflow_engine.store import (
    Run, VersionConflict, claim_next_run, latest_version, lock_next_queued, queue_run, save_workflow,
)
from workflow_engine.tests.tools import make_registry, workflow
from workflow_engine.validation import validate_workflow

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
GREET = {"id": "greet", "type": "tool", "tool": "greet", "input": {"name": "$input.who"}}


def save(session_factory, document, author="tester"):
    with session_factory() as session:
        return save_workflow(session, validate_workflow(document, make_registry()), author, NOW)


def queue_two(session_factory) -> tuple[int, int]:
    version, _ = save(session_factory, workflow(GREET))
    with session_factory() as session:
        ids = [queue_run(session, version, {"who": "ada"}, started_by="t", token_budget=10, now=NOW).id for _ in range(2)]
    return ids[0], ids[1]


def test_two_runners_never_claim_the_same_run(session_factory, engine):
    first, second = queue_two(session_factory)
    timeout = "SET LOCK_TIMEOUT 5000" if engine.dialect.name == "mssql" else "SET lock_timeout = '5s'"

    with session_factory() as runner_a:
        assert lock_next_queued(runner_a).id == first  # A holds the lock, not yet committed
        with session_factory() as runner_b:
            runner_b.execute(text(timeout))  # a missing skip-locked hint would block here instead of moving on
            assert claim_next_run(runner_b, "runner-b", NOW) == second
            assert claim_next_run(runner_b, "runner-b", NOW) is None
        runner_a.rollback()

    with session_factory() as session:
        assert claim_next_run(session, "runner-a", NOW) == first


def test_saving_an_identical_document_keeps_the_version_and_a_change_adds_one(session_factory):
    first, created = save(session_factory, workflow(GREET))
    again, created_again = save(session_factory, workflow(GREET), author="someone else")
    changed = workflow(GREET)
    changed["name"] = "Greeting, politer"
    second, created_second = save(session_factory, changed)

    assert (first.version, created) == (1, True)
    assert (again.id, created_again) == (first.id, False)
    assert (second.version, created_second) == (2, True)
    with session_factory() as session:
        assert latest_version(session, "workflow", "greeting").id == second.id


def test_every_version_stays_readable_newest_first(session_factory):
    save(session_factory, workflow(GREET), author="ada")
    save(session_factory, {**workflow(GREET), "name": "Second"}, author="bo")
    save(session_factory, {**workflow(GREET), "name": "Third"}, author="ada")

    with session_factory() as session:
        versions = store.definition_versions(session, "workflow", "greeting")
        assert [(v.version, v.author) for v in versions] == [(3, "ada"), (2, "bo"), (1, "ada")]
        assert store.definition_version(session, "workflow", "greeting", 2).document["name"] == "Second"
        assert store.definition_version(session, "workflow", "greeting", 9) is None
        assert store.definition_versions(session, "workflow", "nope") == []
        assert store.definition_version(session, "skill", "greeting", 1) is None


def test_a_save_that_loses_a_race_is_a_version_conflict(session_factory, monkeypatch):
    first, _ = save(session_factory, workflow(GREET))
    stale = first  # both editors loaded version 1; the other one saves version 2 first
    changed = workflow(GREET)
    changed["name"] = "Theirs"
    save(session_factory, changed)
    monkeypatch.setattr(store, "latest_version", lambda session, kind, slug: stale)
    mine = workflow(GREET)
    mine["name"] = "Mine"

    with pytest.raises(VersionConflict):
        save(session_factory, mine)

    monkeypatch.undo()
    with session_factory() as session:
        assert latest_version(session, "workflow", "greeting").document["name"] == "Theirs"


def test_documents_text_and_times_round_trip_unchanged(session_factory):
    document = workflow(GREET)
    document["description"] = "Détection — 検出 ✓"
    version, _ = save(session_factory, document, author="Zoë")
    with session_factory() as session:
        run = queue_run(session, version, {"who": "Ada ✓", "nested": [1, {"a": None}]}, started_by="Zoë",
                        token_budget=10, now=NOW)

    with session_factory() as session:
        stored = session.get(Run, run.id)
        assert stored.input == {"who": "Ada ✓", "nested": [1, {"a": None}]}
        assert stored.queued_at == NOW
        assert stored.started_by == "Zoë"
        assert latest_version(session, "workflow", "greeting").document["description"] == "Détection — 検出 ✓"
