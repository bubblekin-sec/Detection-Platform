"""Built-in skills and workflows (app/workflows/seed/*.json), added by `cli seed-workflows`.

Only definitions that are missing are added. An existing one is never given a new version, because engineers edit
seeded definitions in the library and a deploy must not undo that.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session

from workflow_engine import Caps, Invalid, ToolRegistry, validate_skill, validate_workflow
from workflow_engine.store import latest_skill, latest_version, save_skill, save_workflow

SEED_DIR = Path(__file__).parent / "seed"


def seed_definitions(session: Session, registry: ToolRegistry, caps: Caps, author: str) -> dict[str, list[str]]:
    """Skills first, so the workflows that use them validate. A definition that no longer validates (say a seeded
    workflow against a skill an engineer has since changed) is reported under "invalid" and skipped: the compose and
    Azure migrate job runs this, and the API and worker wait for that job."""
    result: dict[str, list[str]] = {"added": [], "existing": [], "invalid": []}
    now = datetime.now(UTC)
    for kind in ("skill", "workflow"):
        for path in sorted(SEED_DIR.glob(f"*.{kind}.json")):
            document = json.loads(path.read_text(encoding="utf-8"))
            label = f"{kind} {document['slug']}"
            if latest_version(session, kind, document["slug"]) is not None:
                result["existing"].append(label)
                continue
            try:
                if kind == "skill":
                    save_skill(session, validate_skill(document, caps, registry), author, now)
                else:
                    definition = validate_workflow(document, registry, caps, skills=lambda slug: latest_skill(session, slug))
                    save_workflow(session, definition, author, now)
            except Invalid as invalid:
                result["invalid"].append(f"{label} ({'; '.join(invalid.errors)})")
                continue
            result["added"].append(label)
    return result
