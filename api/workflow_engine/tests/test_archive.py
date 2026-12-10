"""Archiving: out of use everywhere a definition can be listed, run, triggered, saved or exported, and back again."""

import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from workflow_engine.export import export_definitions
from workflow_engine.importing import apply_import, plan_import
from workflow_engine.store import (
    NotRerunnable, Run, StillUsed, TriggerFire, archive_definition, definition_versions, find_definition,
    latest_definitions, latest_skill, latest_version, queue_rerun, restore_definition, save_skill, save_workflow,
)
from workflow_engine.tests.tools import BEHAVIOURS_SKILL, make_registry, workflow
from workflow_engine.triggers import NoLongerFits, fire_due_schedules, queue_checked_run
from workflow_engine.validation import Invalid, validate_skill, validate_workflow

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
GREET = {"id": "greet", "type": "tool", "tool": "greet", "input": {"name": "hello"}}
FIND = {"id": "find", "type": "skill", "skill": "find-behaviours", "input": {"text": "x"}}


@pytest.fixture
def session(session_factory):
    with session_factory() as session:
        yield session


def save(session, *steps, **changes):
    document = workflow(*steps, inputs=[]) | changes
    definition = validate_workflow(document, make_registry(), skills=lambda slug: latest_skill(session, slug))
    return save_workflow(session, definition, "tester", NOW)[0]


def archive(session, kind="workflow", slug="greeting"):
    return archive_definition(session, kind, slug, by="ann", now=NOW)


def run(session, version):
    return queue_checked_run(session, version, {}, make_registry(), max_budget=500, started_by="ann", now=NOW)


def test_an_archived_workflow_starts_nothing_until_it_is_restored(session):
    version = save(session, GREET, trigger={"type": "schedule", "daily_at": "07:00", "input": {}})
    failed = run(session, version)
    failed.status = "failed"
    session.commit()

    row = archive(session)

    def fire():
        return fire_due_schedules(session, make_registry(), max_budget=500, max_per_day=5, now=NOW)

    assert (row.archived_at is not None, row.archived_by) == (True, "ann")
    assert latest_definitions(session, "workflow") == []
    assert [found.slug for found, _ in latest_definitions(session, "workflow", archived=True)] == ["greeting"]
    with pytest.raises(NoLongerFits, match="This workflow is archived. Restore it to run it."):
        run(session, version)
    with pytest.raises(NotRerunnable, match="archived workflow"):
        queue_rerun(session, failed.id, started_by="ann", token_budget=1, now=NOW)
    assert fire() == [] and session.scalars(select(TriggerFire)).all() == []
    assert len(definition_versions(session, "workflow", "greeting")) == 1
    assert session.get(Run, failed.id) is not None

    restore_definition(session, "workflow", "greeting")

    assert [found.status for found in fire()] == ["queued"]
    assert find_definition(session, "workflow", "greeting").archived_by is None


def test_nothing_is_saved_under_an_archived_slug(session):
    save(session, GREET)
    archive(session)

    with pytest.raises(Invalid, match="slug: an archived workflow has this slug"):
        save(session, GREET, name="Another")

    assert latest_version(session, "workflow", "greeting").version == 1


def test_a_skill_is_archived_only_when_no_workflow_in_use_calls_it_then_none_can(session):
    save_skill(session, validate_skill(BEHAVIOURS_SKILL), "tester", NOW)
    loop = {"id": "each", "type": "for_each", "items": "$steps.count.output.labels", "steps": [FIND]}
    version = save(session, {"id": "count", "type": "tool", "tool": "counter"}, loop)

    with pytest.raises(StillUsed) as used:
        archive(session, "skill", "find-behaviours")
    assert used.value.workflows == ["greeting"]

    archive(session)
    archive(session, "skill", "find-behaviours")
    restore_definition(session, "workflow", "greeting")

    with pytest.raises(NoLongerFits, match="no saved skill 'find-behaviours'"):
        run(session, version)


def test_an_unknown_definition_cannot_be_archived_and_archiving_twice_keeps_who_did_it(session):
    save(session, GREET)
    archive(session)

    assert archive_definition(session, "workflow", "greeting", by="bob", now=NOW).archived_by == "ann"
    with pytest.raises(LookupError):
        archive(session, slug="nobody")
    with pytest.raises(LookupError):
        restore_definition(session, "workflow", "nobody")


def test_the_export_drops_an_archived_definition_s_file_and_an_import_leaves_it_archived(session, tmp_path):
    save(session, GREET)
    export_definitions(session, tmp_path)
    file = tmp_path / "workflows" / "greeting.json"
    written = file.read_bytes()
    archive(session)

    file.write_bytes(written + b"\n")
    edited = export_definitions(session, tmp_path)
    assert (edited.removed, len(edited.conflicts), file.exists()) == ([], 1, True)

    file.write_bytes(written)
    [item] = plan_import(session, tmp_path, make_registry())
    assert item.status == "archived"
    assert export_definitions(session, tmp_path).removed == ["workflows/greeting.json"]
    assert not file.exists()
    again = export_definitions(session, tmp_path)
    assert (again.removed, again.conflicts) == ([], [])

    restore_definition(session, "workflow", "greeting")
    assert export_definitions(session, tmp_path).written == ["workflows/greeting.json"]


def test_an_import_leaves_an_archived_workflow_and_its_archived_skill_alone_and_takes_the_rest(session, tmp_path):
    save_skill(session, validate_skill(BEHAVIOURS_SKILL), "tester", NOW)
    save(session, FIND)
    export_definitions(session, tmp_path)
    archive(session)
    archive(session, "skill", "find-behaviours")
    (tmp_path / "workflows" / "other.json").write_text(json.dumps(workflow(GREET, inputs=[]) | {"slug": "other"}), encoding="utf-8")

    items = plan_import(session, tmp_path, make_registry())

    assert [(item.path, item.status) for item in items] == [
        ("skills/find-behaviours.json", "archived"), ("workflows/greeting.json", "archived"), ("workflows/other.json", "new")]
    assert len(apply_import(session, items, "tester", NOW)) == 1


def test_a_run_is_not_rerun_with_a_skill_archived_since(session):
    save_skill(session, validate_skill(BEHAVIOURS_SKILL), "tester", NOW)
    failed = run(session, save(session, FIND))
    failed.status = "failed"
    session.commit()
    save(session, GREET)  # the next version no longer uses the skill
    archive(session, "skill", "find-behaviours")

    with pytest.raises(NotRerunnable, match="archived skill \\(find-behaviours\\)"):
        queue_rerun(session, failed.id, started_by="ann", token_budget=1, now=NOW)
