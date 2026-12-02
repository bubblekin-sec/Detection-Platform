"""Rebuild enterprise-techniques.json from MITRE's ATT&CK Enterprise STIX bundle.

Usage (in api/):
  uv run python -m workflow_engine.attack.build <enterprise-attack.json> <mitre/cti commit>

Download the bundle from https://github.com/mitre/cti (enterprise-attack/enterprise-attack.json) at a pinned commit.
The bundle is treated as data: only a few known fields are read, and every value is checked before it is kept.
"""

import json
import re
import sys
from pathlib import Path

from workflow_engine.attack import DATA_FILE, NOTICE

TECHNIQUE_ID = re.compile(r"^T\d{4}(\.\d{3})?$")
TACTIC = re.compile(r"^[a-z-]{1,40}$")


def _attack_id(item: dict) -> str | None:
    for reference in item.get("external_references") or []:
        if isinstance(reference, dict) and reference.get("source_name") == "mitre-attack":
            external_id = reference.get("external_id")
            if isinstance(external_id, str) and TECHNIQUE_ID.match(external_id):
                return external_id
    return None


def build(bundle: dict, commit: str) -> dict:
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("commit must be a full 40-character git sha")
    objects = [item for item in bundle.get("objects", []) if isinstance(item, dict)]
    # Release bundles carry an x-mitre-collection with the ATT&CK version; the repository's master bundle may not.
    version = next((str(item.get("x_mitre_version")) for item in objects if item.get("type") == "x-mitre-collection"),
                   f"mitre/cti@{commit[:7]}")
    by_stix_id: dict[str, str] = {}
    techniques: dict[str, dict] = {}
    for item in objects:
        if item.get("type") != "attack-pattern":
            continue
        technique_id = _attack_id(item)
        name = item.get("name")
        if technique_id is None or not isinstance(name, str):
            continue
        by_stix_id[str(item.get("id"))] = technique_id
        status = "revoked" if item.get("revoked") else "deprecated" if item.get("x_mitre_deprecated") else "active"
        tactics = sorted({
            phase["phase_name"] for phase in item.get("kill_chain_phases") or []
            if isinstance(phase, dict) and phase.get("kill_chain_name") == "mitre-attack"
            and isinstance(phase.get("phase_name"), str) and TACTIC.match(phase["phase_name"])
        })
        entry = {"name": name.strip()[:200], "tactics": tactics, "status": status}
        # The same id can appear twice (a revoked object and its successor): keep the active one.
        if technique_id not in techniques or techniques[technique_id]["status"] != "active":
            techniques[technique_id] = entry
    for item in objects:
        if item.get("type") == "relationship" and item.get("relationship_type") == "revoked-by":
            old, new = by_stix_id.get(str(item.get("source_ref"))), by_stix_id.get(str(item.get("target_ref")))
            if old and new and old != new and techniques.get(old, {}).get("status") == "revoked":
                techniques[old]["replaced_by"] = new
    return {
        "notice": NOTICE,
        "source": f"https://github.com/mitre/cti/blob/{commit}/enterprise-attack/enterprise-attack.json",
        "attack_version": version,
        "techniques": dict(sorted(techniques.items())),
    }


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    bundle = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    data = build(bundle, argv[1])
    DATA_FILE.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    counts = {}
    for entry in data["techniques"].values():
        counts[entry["status"]] = counts.get(entry["status"], 0) + 1
    print(f"ATT&CK {data['attack_version']}: {counts} -> {DATA_FILE.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
