"""MITRE ATT&CK Enterprise technique ids: whether an id exists, is retired, or was replaced.

The data file is trimmed from MITRE's STIX bundle by `build.py` (provenance inside the file). A host may point
`AttackCatalog.load` at its own file built the same way, for example from a newer ATT&CK release.
"""

import json
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Literal

DATA_FILE = Path(__file__).parent / "enterprise-techniques.json"
NOTICE = (
    "MITRE ATT&CK(R) technique data. (c) The MITRE Corporation. This work is reproduced and distributed with the "
    "permission of The MITRE Corporation. See https://attack.mitre.org/resources/legal-and-branding/terms-of-use/"
)
TECHNIQUE_ID = re.compile(r"^T\d{4}(\.\d{3})?$")
Status = Literal["active", "deprecated", "revoked", "unknown", "malformed"]


@dataclass(frozen=True)
class TechniqueCheck:
    given: str
    id: str  # normalised (upper case, trimmed); the replacement's id when a revoked id was replaced
    status: Status
    name: str | None = None
    replaced: str | None = None  # the revoked id this one replaced


def normalise(technique_id: str) -> str:
    return technique_id.strip().upper()


def parent(technique_id: str) -> str:
    """T1059.001 -> T1059; a technique is its own parent."""
    return technique_id.split(".", 1)[0]


@dataclass(frozen=True)
class AttackCatalog:
    version: str
    techniques: dict[str, dict]

    @classmethod
    def load(cls, path: Path = DATA_FILE) -> "AttackCatalog":
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(version=data.get("attack_version", ""), techniques=data["techniques"])

    def check(self, technique_id: str) -> TechniqueCheck:
        """What to do with an id: keep it (active), use its replacement (revoked with a successor), or drop it."""
        given = technique_id
        normalised = normalise(technique_id)
        if not TECHNIQUE_ID.match(normalised):
            return TechniqueCheck(given, normalised, "malformed")
        entry = self.techniques.get(normalised)
        if entry is None:
            return TechniqueCheck(given, normalised, "unknown")
        # Follow revocations to the end: T1150 was replaced by T1547.011, itself later replaced by T1647.
        current, seen = normalised, {normalised}
        while entry["status"] == "revoked" and entry.get("replaced_by") in self.techniques:
            current = entry["replaced_by"]
            if current in seen:  # a cycle in the data: treat as having no successor
                return TechniqueCheck(given, normalised, "revoked", self.techniques[normalised]["name"])
            seen.add(current)
            entry = self.techniques[current]
        replaced = normalised if current != normalised else None
        return TechniqueCheck(given, current, entry["status"], entry["name"], replaced=replaced)


@cache
def default_catalog() -> AttackCatalog:
    return AttackCatalog.load()
