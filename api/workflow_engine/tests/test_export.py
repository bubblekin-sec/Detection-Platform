"""Exporting the library to files: deterministic, and never overwriting a hand edit."""

import json
from datetime import UTC, datetime

import pytest

from workflow_engine.export import MANIFEST, ExportRefused, export_definitions
from workflow_engine.store import save_skill, save_workflow
from workflow_engine.tests.tools import BEHAVIOURS_SKILL, make_registry, workflow
from workflow_engine.validation import validate_skill, validate_workflow

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
GREET = {"id": "greet", "type": "tool", "tool": "greet", "input": {"name": "$input.who"}}


def save(session_factory, document):
    with session_factory() as session:
        save_workflow(session, validate_workflow(document, make_registry()), "tester", NOW)


@pytest.fixture
def library(session_factory):
    with session_factory() as session:
        save_skill(session, validate_skill(BEHAVIOURS_SKILL), "tester", NOW)
    save(session_factory, workflow(GREET))
    return session_factory


def export(session_factory, root):
    with session_factory() as session:
        return export_definitions(session, root)


def snapshot(root):
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def test_the_latest_version_of_each_definition_is_written_as_json_that_can_be_saved_back(library, tmp_path):
    result = export(library, tmp_path)

    assert result.written == ["skills/find-behaviours.json", "workflows/greeting.json"]
    written = (tmp_path / "workflows" / "greeting.json").read_bytes()
    assert written.endswith(b"}\n") and b"\r" not in written
    document = json.loads(written)
    assert validate_workflow(document, make_registry()).document() == document
    assert list(document)[:3] == ["format_version", "kind", "slug"]
    manifest = json.loads((tmp_path / MANIFEST).read_text(encoding="utf-8"))
    assert manifest["versions"] == {"skills/find-behaviours.json": 1, "workflows/greeting.json": 1}
    assert set(manifest["files"]) == {"skills/find-behaviours.json", "workflows/greeting.json"}


def test_exporting_twice_gives_the_same_bytes_and_a_new_version_rewrites_only_its_file(library, tmp_path):
    export(library, tmp_path)
    first = snapshot(tmp_path)
    again = export(library, tmp_path)
    assert (again.written, again.unchanged, snapshot(tmp_path)) == ([], 2, first)

    changed = workflow(GREET)
    changed["name"] = "Greeting, politer"
    save(library, changed)
    result = export(library, tmp_path)

    assert result.written == ["workflows/greeting.json"]
    assert json.loads((tmp_path / "workflows" / "greeting.json").read_bytes())["name"] == "Greeting, politer"
    assert json.loads((tmp_path / MANIFEST).read_bytes())["versions"]["workflows/greeting.json"] == 2


def test_a_hand_edited_or_hand_added_file_is_a_conflict_and_left_alone(library, tmp_path):
    export(library, tmp_path)
    edited = tmp_path / "workflows" / "greeting.json"
    edited.write_bytes(b'{"edited": true}\n')
    save(library, workflow(GREET) | {"name": "Greeting two"})
    (tmp_path / "skills" / "find-behaviours.json").unlink()

    result = export(library, tmp_path)

    assert result.conflicts == ["workflows/greeting.json: edited by hand since the last export (edit it in the library)"]
    assert edited.read_bytes() == b'{"edited": true}\n'
    assert result.written == ["skills/find-behaviours.json"]  # a deleted file is simply written again
    manifest = json.loads((tmp_path / MANIFEST).read_bytes())
    assert manifest["versions"]["workflows/greeting.json"] == 1  # still what is on disk's origin

    (tmp_path / "workflows" / "greeting.json").unlink()
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    (fresh / "workflows").mkdir()
    (fresh / "workflows" / "greeting.json").write_bytes(b"{}\n")
    assert export(library, fresh).conflicts == [
        "workflows/greeting.json: a file the platform didn't write is in this definition's place"]


@pytest.mark.parametrize("manifest", ["not json", '{"files": []}', '{"files": {"../outside.json": "x"}}'])
def test_a_missing_folder_or_an_untrustworthy_manifest_refuses_before_writing(library, tmp_path, manifest):
    with pytest.raises(ExportRefused, match="is not a folder"):
        export(library, tmp_path / "missing")

    (tmp_path / MANIFEST).write_text(manifest, encoding="utf-8")
    with pytest.raises(ExportRefused):
        export(library, tmp_path)
    assert snapshot(tmp_path) == {MANIFEST: manifest.encode()}
