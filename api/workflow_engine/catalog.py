"""Detection catalog entries and an in-memory search over them.

A host whose catalog is a JSON file (or anything it can load into memory) maps its entries onto `CatalogEntry` and
uses `InMemoryCatalog`; one with a search service implements `ports.CatalogProvider` instead.

Technique search says how each rule relates to the technique asked about:
  exact             the rule is tagged with that technique
  parent_technique  asked about a sub-technique (T1059.001), the rule is tagged with its parent (T1059): broader
  sub_technique     asked about a technique (T1059), the rule is tagged with one of its sub-techniques: narrower
"""

import json
import re
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from workflow_engine.attack import AttackCatalog, default_catalog, normalise, parent

Relation = Literal["exact", "parent_technique", "sub_technique", "text"]
_TOKEN = re.compile(r"[a-z0-9_.\\/-]{3,}")
_STOPWORDS = frozenset("the and for with from that this into via using use are was were has have its".split())


class Attack(BaseModel):
    tactics: list[str] = Field(default_factory=list)
    techniques: list[str] = Field(default_factory=list)


class CatalogEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    title: str
    attack: Attack = Field(default_factory=Attack)
    query_language: str  # "kql" or "xql" in the enterprise catalog; kept as given
    query: str
    severity: str = ""


class CatalogHit(BaseModel):
    entry: CatalogEntry
    relation: Relation
    asked: str | None = None  # the technique searched for
    matched: str | None = None  # the rule's technique that matched it
    score: float | None = None  # text search only: higher is closer


class InMemoryCatalog:
    """Ids are compared by their current ATT&CK id on both sides: a rule tagged T1562.001 (revoked, now T1685) is
    found when asked about T1685, and the reverse. Catalogs tagged over years need this. `attack` defaults to the
    shipped ATT&CK data; `compare_current_ids=False` compares ids exactly as written."""

    def __init__(self, entries: Iterable[CatalogEntry], attack: AttackCatalog | None = None, *,
                 compare_current_ids: bool = True):
        self.entries = list(entries)
        self._attack = (attack or default_catalog()) if compare_current_ids else None
        # Per entry: {current id: id as the rule is tagged}.
        self._techniques = [{self._current(t): normalise(t) for t in entry.attack.techniques} for entry in self.entries]
        self._title_tokens = [_tokens(entry.title) for entry in self.entries]
        self._query_tokens = [_tokens(entry.query) for entry in self.entries]

    def _current(self, technique_id: str) -> str:
        if self._attack is None:
            return normalise(technique_id)
        check = self._attack.check(technique_id)
        return check.id if check.status == "active" else normalise(technique_id)

    def by_technique(self, technique_ids: list[str]) -> list[CatalogHit]:
        hits = []
        for asked in dict.fromkeys(normalise(t) for t in technique_ids):
            current = self._current(asked)
            for entry, tagged in zip(self.entries, self._techniques):
                relation, matched = _relation(current, tagged)
                if relation:
                    hits.append(CatalogHit(entry=entry, relation=relation, asked=asked, matched=tagged[matched]))
        return hits

    def search(self, text: str, limit: int) -> list[CatalogHit]:
        wanted = _tokens(text)
        if not wanted:
            return []
        scored = []
        for entry, title, query in zip(self.entries, self._title_tokens, self._query_tokens):
            score = (2 * len(wanted & title) + len(wanted & query)) / len(wanted)
            if score > 0:
                scored.append((score, entry.id, entry))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [CatalogHit(entry=entry, relation="text", score=round(score, 3)) for score, _, entry in scored[:limit]]


def _relation(asked: str, tagged: dict[str, str]) -> tuple[Relation | None, str | None]:
    """How a rule's current ids relate to the asked id, and which current id matched."""
    if asked in tagged:
        return "exact", asked
    if "." in asked and parent(asked) in tagged:
        return "parent_technique", parent(asked)
    if "." not in asked:
        children = sorted(t for t in tagged if parent(t) == asked and t != asked)
        if children:
            return "sub_technique", children[0]
    return None, None


def _tokens(text: str) -> set[str]:
    """Words, paths and command-line switches, without surrounding punctuation ("dll." and "-enc" become "dll", "enc")."""
    stripped = (token.strip("./\\-") for token in _TOKEN.findall(text.casefold()))
    return {token for token in stripped if len(token) >= 3 and token not in _STOPWORDS}


def load_json_catalog(
    path: Path, map_entry: Callable[[dict[str, Any]], dict[str, Any]] | None = None, attack: AttackCatalog | None = None,
) -> InMemoryCatalog:
    """A catalog from a JSON file holding a list of entries (or {"entries": [...]}). `map_entry` converts each raw
    entry to CatalogEntry's field names, for a catalog that names them differently. `attack` defaults to the shipped
    ATT&CK data (see InMemoryCatalog)."""
    data = json.loads(path.read_text(encoding="utf-8"))
    raw = data["entries"] if isinstance(data, dict) else data
    return InMemoryCatalog((CatalogEntry.model_validate(map_entry(item) if map_entry else item) for item in raw), attack)
