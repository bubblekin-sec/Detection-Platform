"""Import a folder of exported definitions (export.py's layout) into the library: the way to carry skills and workflows
to another database, or back from git.

`plan_import` reads every file and says what importing it would do, writing nothing; `apply_import` saves what the plan
found new or different, each as its definition's next version, skills before the workflows that use them. A file is
checked exactly as saving it would be, a workflow against the skills in the folder first. If any file is refused,
nothing is saved. A file equal to an earlier version in this library is `behind` and left alone: an out-of-date checkout
must not undo what was saved here since. One archived here is `archived` and left alone too. Nothing is ever removed, and the manifest isn't needed or read.

Saving a workflow makes its trigger live, as it does in the editor: show the plan to a person before applying it.
"""

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from workflow_engine.definitions import SkillDefinition, WorkflowDefinition
from workflow_engine.registry import ToolRegistry
from workflow_engine.store import DefinitionVersion, definition_versions, is_archived, latest_skill, latest_version, save_definition
from workflow_engine.validation import Caps, Invalid, validate_skill, validate_workflow

NEW, UPDATE, UNCHANGED, BEHIND, ARCHIVED, REFUSED = "new", "update", "unchanged", "behind", "archived", "refused"
MAX_BYTES = 2_000_000  # a definition is a few kilobytes; a file past this isn't one


class ImportRefused(Exception):
    """Nothing was read or saved: the folder is missing, or the plan holds refused files."""


@dataclass
class ImportItem:
    path: str  # relative to the folder, "skills/<slug>.json"
    status: str
    current: DefinitionVersion | None = None  # the library's latest version, when it has one
    same_as: int | None = None  # `behind`: the earlier version the file equals
    errors: list[str] = field(default_factory=list)  # `refused`
    definition: SkillDefinition | WorkflowDefinition | None = None


def plan_import(
    session: Session, root: Path, registry: ToolRegistry, caps: Caps = Caps(), only: set[str] | None = None,
) -> list[ImportItem]:
    """What importing each file would do, skills first. `only`: these slugs, as a skill, a workflow or both."""
    if not root.is_dir():
        raise ImportRefused(f"{root} is not a folder.")
    files = [(folder, path) for folder in ("skills", "workflows") for path in sorted((root / folder).glob("*.json"))
             if only is None or path.stem in only]
    missing = sorted((only or set()) - {path.stem for _, path in files})
    if missing:
        raise ImportRefused(f"{root} has no file for: {', '.join(missing)}.")
    incoming: dict[str, SkillDefinition] = {}

    def skill(slug: str) -> SkillDefinition | None:
        return incoming.get(slug) or latest_skill(session, slug)

    items = []
    for folder, path in files:
        relative = f"{folder}/{path.name}"
        kind = "skill" if folder == "skills" else "workflow"
        if is_archived(session, kind, path.stem):  # before any check: it may need a skill that is archived too
            items.append(ImportItem(relative, ARCHIVED, latest_version(session, kind, path.stem)))
            continue
        try:
            document = _read(path)
            definition = (validate_skill(document, caps, registry) if folder == "skills"
                          else validate_workflow(document, registry, caps, skills=skill))
            if definition.slug != path.stem:
                raise Invalid([f"slug: is '{definition.slug}', but the file is named '{path.stem}'"])
        except Invalid as invalid:
            items.append(ImportItem(relative, REFUSED, errors=invalid.errors))
            continue
        item = _compared(session, relative, definition)
        if folder == "skills" and item.status in (NEW, UPDATE):
            incoming[definition.slug] = definition
        items.append(item)
    return items


def apply_import(session: Session, items: list[ImportItem], author: str, now: datetime) -> list[DefinitionVersion]:
    """Save the plan's new and changed definitions, in its order; returns the versions saved. Each is its own commit
    (VersionConflict when someone saves the same one meanwhile); running the import again carries on."""
    if any(item.status == REFUSED for item in items):
        raise ImportRefused("Nothing was saved: correct the refused files first.")
    saved = []
    for item in items:
        if item.status in (NEW, UPDATE) and item.definition is not None:
            version, created = save_definition(session, item.definition, author, now)
            if created:
                saved.append(version)
    return saved


def _compared(session: Session, relative: str, definition: SkillDefinition | WorkflowDefinition) -> ImportItem:
    versions = definition_versions(session, definition.kind, definition.slug)  # newest first
    document = definition.document()
    if not versions:
        return ImportItem(relative, NEW, definition=definition)
    equal = next((version.version for version in versions if version.document == document), None)
    if equal is None:
        return ImportItem(relative, UPDATE, versions[0], definition=definition)
    if equal == versions[0].version:
        return ImportItem(relative, UNCHANGED, versions[0], definition=definition)
    return ImportItem(relative, BEHIND, versions[0], same_as=equal, definition=definition)


def _read(path: Path) -> object:
    try:
        if path.stat().st_size > MAX_BYTES:
            raise Invalid([f"larger than {MAX_BYTES:,} bytes: not a definition"])
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise Invalid([f"could not be read ({type(error).__name__})"]) from None
    except (ValueError, RecursionError) as error:  # bad JSON or bad UTF-8
        raise Invalid([f"not valid JSON: {error}"]) from None
