"""Importing exported definitions: a preview first, all or nothing, and never undoing what the library saved since."""

import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, func, select

from workflow_engine.export import export_definitions
from workflow_engine.importing import ImportRefused, apply_import, plan_import
from workflow_engine.store import Definition, DefinitionVersion, latest_version, save_skill, save_workflow
from workflow_engine.tests.tools import BEHAVIOURS_SKILL, make_registry, workflow
from workflow_engine.validation import validate_skill, validate_workflow

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
FIND = {"id": "find", "type": "skill", "skill": "find-behaviours", "input": {"text": "$input.who"}}


@pytest.fixture
def folder(session_factory, tmp_path):
    """A skill and the workflow that uses it, exported; the library still holds both at v1."""
    with session_factory() as session:
        skill = validate_skill(BEHAVIOURS_SKILL)
        save_skill(session, skill, "tester", NOW)
        save_workflow(session, validate_workflow(workflow(FIND), make_registry(), skills=lambda slug: skill), "tester", NOW)
        export_definitions(session, tmp_path)
    return tmp_path


def plan(session_factory, folder, only=None):
    with session_factory() as session:
        return {item.path: item for item in plan_import(session, folder, make_registry(), only=only)}


def load(session_factory, folder) -> list[int]:
    with session_factory() as session:
        return [version.version for version in apply_import(
            session, plan_import(session, folder, make_registry()), "importer", NOW)]


def empty(session_factory):
    with session_factory() as session:
        session.execute(delete(DefinitionVersion))
        session.execute(delete(Definition))
        session.commit()


def rewrite(path, **changes):
    path.write_text(json.dumps(json.loads(path.read_text(encoding="utf-8")) | changes), encoding="utf-8")


def test_an_exported_library_loads_into_an_empty_one_and_again_changes_nothing(session_factory, folder):
    empty(session_factory)

    planned = plan(session_factory, folder)
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Definition)) == 0  # planning saves nothing

    assert [(path, item.status) for path, item in planned.items()] == [
        ("skills/find-behaviours.json", "new"), ("workflows/greeting.json", "new")]
    assert load(session_factory, folder) == [1, 1]
    assert {item.status for item in plan(session_factory, folder).values()} == {"unchanged"}
    assert load(session_factory, folder) == []
    with session_factory() as session:
        assert latest_version(session, "workflow", "greeting").author == "importer"


def test_a_changed_file_becomes_the_next_version(session_factory, folder):
    rewrite(folder / "workflows" / "greeting.json", name="Greeting, politer")

    assert plan(session_factory, folder)["workflows/greeting.json"].status == "update"
    assert load(session_factory, folder) == [2]


def test_a_file_the_library_has_moved_past_is_left_alone(session_factory, folder):
    original = (folder / "workflows" / "greeting.json").read_bytes()
    rewrite(folder / "workflows" / "greeting.json", name="Saved since")
    load(session_factory, folder)
    (folder / "workflows" / "greeting.json").write_bytes(original)

    item = plan(session_factory, folder)["workflows/greeting.json"]

    assert (item.status, item.same_as, item.current.version) == ("behind", 1, 2)
    assert load(session_factory, folder) == []


def test_a_workflow_is_checked_against_the_skills_in_the_folder(session_factory, folder):
    skill = json.loads((folder / "skills" / "find-behaviours.json").read_text(encoding="utf-8"))
    schema = {"type": "object", "properties": {"article": {"type": "string"}}, "required": ["article"]}
    rewrite(folder / "skills" / "find-behaviours.json", input_schema=schema)

    planned = plan(session_factory, folder)

    assert skill["input_schema"] != schema
    assert planned["workflows/greeting.json"].errors == [
        "steps.0.input.article: required by skill 'find-behaviours'",
        "steps.0.input.text: skill 'find-behaviours' has no input 'text'"]
    with pytest.raises(ImportRefused):
        load(session_factory, folder)
    assert plan(session_factory, folder)["skills/find-behaviours.json"].current.version == 1  # not saved either


def test_files_that_are_not_this_definition_are_refused_with_the_reason(session_factory, folder):
    (folder / "workflows" / "broken.json").write_text("{", encoding="utf-8")
    (folder / "workflows" / "binary.json").write_bytes(b"\xff\xfe")
    (folder / "workflows" / "list.json").write_text("[]", encoding="utf-8")
    (folder / "workflows" / "renamed.json").write_bytes((folder / "workflows" / "greeting.json").read_bytes())
    (folder / "workflows" / "a-skill.json").write_bytes((folder / "skills" / "find-behaviours.json").read_bytes())

    planned = plan(session_factory, folder)

    refused = {path for path, item in planned.items() if item.status == "refused"}
    assert refused == {f"workflows/{name}.json" for name in ("broken", "binary", "list", "renamed", "a-skill")}
    assert planned["workflows/renamed.json"].errors == ["slug: is 'greeting', but the file is named 'renamed'"]


def test_only_named_definitions_are_planned_and_an_unknown_name_or_folder_stops_it(session_factory, folder):
    assert list(plan(session_factory, folder, only={"greeting"})) == ["workflows/greeting.json"]
    with pytest.raises(ImportRefused, match="no file for: nobody"):
        plan(session_factory, folder, only={"greeting", "nobody"})
    with pytest.raises(ImportRefused, match="is not a folder"):
        plan(session_factory, folder / "missing")
