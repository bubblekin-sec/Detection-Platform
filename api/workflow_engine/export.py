"""Export the library (the latest version of every skill and workflow) to a folder of JSON files, for git.

  skills/<slug>.json       the skill document
  workflows/<slug>.json    the workflow document
  .platform-manifest.json  every file the export wrote, its sha256 and the version it holds

Each file is the canonical stored document (definitions.*.document()), two-space indented, UTF-8, LF, with a final
newline, so the same library always gives the same bytes and a file can be sent back unchanged to the host's save
endpoint. Modelled on the host's rules sync: a file written by the export and since edited by hand, or a file the
export didn't write in a definition's place, is a conflict and left alone; a missing folder or a manifest that can't be
trusted stops the export before anything is written. An archived definition isn't exported, and the file an earlier
export wrote for it is removed unless it was edited since.
Nothing is committed: that is a person's (or a pipeline's) step. importing.py loads such a folder into a library.
"""

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

from workflow_engine.definitions import SkillDefinition, WorkflowDefinition
from workflow_engine.store import latest_definitions

MANIFEST = ".platform-manifest.json"
_FOLDERS = {"skill": ("skills", SkillDefinition), "workflow": ("workflows", WorkflowDefinition)}


class ExportRefused(Exception):
    """Nothing was written: the folder is missing, or its manifest can't be trusted."""


@dataclass
class ExportResult:
    written: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)  # of definitions archived since the last export
    unchanged: int = 0
    conflicts: list[str] = field(default_factory=list)  # "path: reason"


def export_definitions(session: Session, root: Path) -> ExportResult:
    if not root.is_dir():
        raise ExportRefused(f"{root} is not a folder. Create it, or pass --dir / set WORKFLOWS_DIR.")
    root = root.resolve()
    files, versions = _read_manifest(root)  # checked before anything is written
    result = ExportResult()
    new_files, new_versions = dict(files), dict(versions)  # entries for definitions not exported now are kept
    for relative, version, content in _desired(session):
        path = _inside(root, relative)
        on_disk = path.read_bytes() if path.is_file() else None
        if on_disk == content:
            result.unchanged += 1
        elif on_disk is not None and relative not in files:
            result.conflicts.append(f"{relative}: a file the platform didn't write is in this definition's place")
            continue
        elif on_disk is not None and _sha(on_disk) != files[relative]:
            result.conflicts.append(f"{relative}: edited by hand since the last export (edit it in the library)")
            continue
        else:
            _write(path, content)
            result.written.append(relative)
        new_files[relative], new_versions[relative] = _sha(content), version
    for relative in sorted(_path(kind, row.slug) for kind in _FOLDERS
                           for row, _ in latest_definitions(session, kind, archived=True)):
        path = _inside(root, relative)
        if relative not in files:
            continue  # never exported, or not ours to remove
        if path.is_file() and _sha(path.read_bytes()) != files[relative]:
            result.conflicts.append(f"{relative}: archived in the library, but edited by hand since the last export")
            continue
        if path.is_file():
            path.unlink()
            result.removed.append(relative)
        del new_files[relative]
        new_versions.pop(relative, None)
    _write_manifest(root, new_files, new_versions)
    return result


def definition_bytes(kind: str, document: dict[str, Any]) -> bytes:
    """The exported bytes of a stored document: re-canonicalised through its model, so the field order never depends
    on how the database returned the JSON."""
    try:
        document = _FOLDERS[kind][1].model_validate(document).document()
    except ValidationError:  # stored before a format change: export it as stored, keys sorted
        return _json(document, sort_keys=True)
    return _json(document)


def _desired(session: Session) -> list[tuple[str, int, bytes]]:
    return [(_path(kind, definition.slug), version.version, definition_bytes(kind, version.document))
            for kind in _FOLDERS for definition, version in latest_definitions(session, kind)]


def _path(kind: str, slug: str) -> str:
    return f"{_FOLDERS[kind][0]}/{slug}.json"


def _read_manifest(root: Path) -> tuple[dict[str, str], dict[str, int]]:
    path = root / MANIFEST
    if not path.is_file():
        return {}, {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ExportRefused(f"{path} is not valid JSON ({error}); resolve it (e.g. a merge conflict) and export "
                            "again.") from error
    files = data.get("files") if isinstance(data, dict) else None
    versions = data.get("versions", {}) if isinstance(data, dict) else None
    if not isinstance(files, dict) or not isinstance(versions, dict):
        raise ExportRefused(f'{path} has no "files" mapping; restore it from git and export again.')
    for name in files:
        try:
            _inside(root, str(name))
        except ValueError as error:
            raise ExportRefused(f"{path} lists a path outside the folder: {name}") from error
    return ({str(name): str(digest) for name, digest in files.items()},
            {str(name): number for name, number in versions.items() if isinstance(number, int)})


def _write_manifest(root: Path, files: dict[str, str], versions: dict[str, int]) -> None:
    content = _json({
        "about": "Files written by `export-workflows` from the workflow library. Edit definitions in the library, "
                 "not here.",
        "files": dict(sorted(files.items())),
        "versions": dict(sorted(versions.items())),
    }, sort_keys=True)
    path = root / MANIFEST
    if not path.is_file() or path.read_bytes() != content:
        _write(path, content)


def _inside(root: Path, relative: str) -> Path:
    path = (root / relative).resolve()
    if root not in path.parents:
        raise ValueError(f"Refusing a path outside the folder: {relative}")
    return path


def _json(data: dict[str, Any], *, sort_keys: bool = False) -> bytes:
    return (json.dumps(data, indent=2, sort_keys=sort_keys, ensure_ascii=False) + "\n").encode()


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _write(path: Path, content: bytes) -> None:
    """Atomic replace through a new, randomly named temp file (O_EXCL), so a planted symlink at a predictable temp
    name can't redirect the write outside the folder."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(content)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
