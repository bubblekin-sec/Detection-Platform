"""Tools every host gets: deterministic checks on what a skill produced, and detection catalog search.

  verify_quotes       keep items whose quote appears in the source text (case-insensitive, whitespace collapsed)
  check_techniques    keep valid ATT&CK technique ids, replace revoked ones by their successor, drop the rest
  catalog_candidates  catalog rules for some techniques and a description (needs a CatalogProvider)
  coverage_report     a judged for_each over behaviours, checked and rolled up by technique (coverage.py)

They work on lists of JSON objects so they can follow any skill whose output has such a list.
"""

from typing import Any

from pydantic import BaseModel, Field

from workflow_engine.attack import AttackCatalog, default_catalog
from workflow_engine.catalog import CatalogHit
from workflow_engine.coverage import CoverageReport, CoverageReportInput, coverage_report
from workflow_engine.ports import CatalogProvider
from workflow_engine.quotes import FoldedText, unescape_markup
from workflow_engine.registry import ToolContext, ToolRegistry

Item = dict[str, Any]


class VerifyQuotesInput(BaseModel):
    text: str = Field(description="The source the quotes must come from, e.g. an article's text.")
    items: list[Item]
    field: str = Field(default="quote", description="The field of each item holding its quote.")


class Span(BaseModel):
    start: int  # UTF-16 offsets into `text`, as browsers index strings
    end: int


class VerifyQuotesOutput(BaseModel):
    verified: list[Item]  # the items whose quote was found, unchanged
    spans: list[Span]  # where each verified item's quote is, in the same order
    unverified: list[Item]
    unverified_count: int
    total: int


class CheckTechniquesInput(BaseModel):
    items: list[Item]
    field: str = Field(default="techniques", description="The field of each item holding its list of technique ids.")


class CheckTechniquesOutput(BaseModel):
    items: list[Item]  # every item, its technique list cleaned (an item may end with none)
    changes: list[str]  # one line per id replaced or dropped, e.g. "item 2: T1086 is revoked, replaced by T1059.001"
    dropped_count: int
    replaced_count: int
    attack_version: str


class CatalogCandidatesInput(BaseModel):
    techniques: list[str] = Field(default_factory=list, max_length=20)
    text: str = Field(default="", max_length=4000, description="A description to match rule titles and queries against.")
    limit: int = Field(default=10, ge=1, le=50, description="At most this many text matches.")
    technique_limit: int | None = Field(
        default=None, ge=1, le=100,
        description="At most this many technique matches, exact first, then parent, then sub-technique (all when unset). "
                    "Set it when the candidates feed a step with a size limit: a broad technique can match many rules.")


class Candidate(BaseModel):
    id: str
    title: str
    techniques: list[str]
    query_language: str
    query: str
    severity: str
    relation: str  # exact, parent_technique, sub_technique or text (catalog.py)
    asked: str | None
    matched: str | None
    score: float | None


class CatalogCandidatesOutput(BaseModel):
    candidates: list[Candidate]


def verify_quotes(given: VerifyQuotesInput, context: ToolContext) -> VerifyQuotesOutput:
    source = FoldedText(given.text, collapse_whitespace=True)
    verified, spans, unverified = [], [], []
    for item in given.items:
        quote = item.get(given.field)
        # Skills see "&" and "<" escaped (runner.render_skill_input) and may copy them that way into a quote. A quote
        # is tried as given first, so text that genuinely contains "&lt;" is still found.
        found = None
        if isinstance(quote, str) and quote.strip():
            found = source.find(quote) or source.find(unescape_markup(quote))
        if found is None:
            unverified.append(item)
        else:
            verified.append(item)
            spans.append(Span(start=found[0], end=found[1]))
    return VerifyQuotesOutput(verified=verified, spans=spans, unverified=unverified,
                              unverified_count=len(unverified), total=len(given.items))


def check_techniques_with(attack: AttackCatalog):
    def check_techniques(given: CheckTechniquesInput, context: ToolContext) -> CheckTechniquesOutput:
        items, changes, dropped, replaced = [], [], 0, 0
        for index, item in enumerate(given.items):
            raw = item.get(given.field)
            kept: list[str] = []
            if raw is not None and not isinstance(raw, list):
                dropped += 1
                changes.append(f"item {index}: {given.field} is not a list ({raw!r}), dropped")
            for technique in raw if isinstance(raw, list) else []:
                if not isinstance(technique, str):
                    dropped += 1
                    changes.append(f"item {index}: {technique!r} is not a technique id, dropped")
                    continue
                check = attack.check(technique)
                if check.status == "active":
                    if check.replaced:
                        replaced += 1
                        changes.append(f"item {index}: {check.replaced} is revoked, replaced by {check.id} ({check.name})")
                    if check.id not in kept:
                        kept.append(check.id)
                elif check.replaced:
                    dropped += 1
                    changes.append(f"item {index}: {check.replaced} was replaced by {check.id}, which is {check.status}, dropped")
                else:
                    dropped += 1
                    reason = {"malformed": "is not a technique id", "unknown": "is not an ATT&CK Enterprise technique",
                              "deprecated": "is deprecated", "revoked": "is revoked with no successor"}[check.status]
                    changes.append(f"item {index}: {technique} {reason}, dropped")
            items.append({**item, given.field: kept})
        return CheckTechniquesOutput(items=items, changes=changes, dropped_count=dropped, replaced_count=replaced,
                                     attack_version=attack.version)

    return check_techniques


def catalog_candidates_with(catalog: CatalogProvider):
    def catalog_candidates(given: CatalogCandidatesInput, context: ToolContext) -> CatalogCandidatesOutput:
        hits: dict[str, CatalogHit] = {}
        for hit in catalog.by_technique(given.techniques):
            current = hits.get(hit.entry.id)
            if current is None or _RANK[hit.relation] < _RANK[current.relation]:
                hits[hit.entry.id] = hit
        if given.technique_limit is not None and len(hits) > given.technique_limit:
            ranked = sorted(hits.values(), key=lambda hit: _RANK[hit.relation])  # stable: catalog order within a rank
            hits = {hit.entry.id: hit for hit in ranked[:given.technique_limit]}
        if given.text.strip():
            # Ask for enough that `limit` text matches remain after dropping rules already found by technique.
            added = 0
            for hit in catalog.search(given.text, given.limit + len(hits)):
                if added < given.limit and hit.entry.id not in hits:
                    hits[hit.entry.id] = hit
                    added += 1
        return CatalogCandidatesOutput(candidates=[
            Candidate(id=hit.entry.id, title=hit.entry.title, techniques=hit.entry.attack.techniques,
                      query_language=hit.entry.query_language, query=hit.entry.query, severity=hit.entry.severity,
                      relation=hit.relation, asked=hit.asked, matched=hit.matched, score=hit.score)
            for hit in hits.values()
        ])

    return catalog_candidates


_RANK = {"exact": 0, "parent_technique": 1, "sub_technique": 2, "text": 3}


def register_builtin_tools(
    registry: ToolRegistry, *, catalog: CatalogProvider | None = None, attack: AttackCatalog | None = None
) -> None:
    """Register the built-in tools. `catalog_candidates` only when a catalog is given; `attack` defaults to the
    ATT&CK data shipped in workflow_engine/attack/."""
    registry.tool(name="verify_quotes", description="Keep items whose quote appears in the text; count the rest.",
                  input_model=VerifyQuotesInput, output_model=VerifyQuotesOutput, for_agents=True)(verify_quotes)
    registry.tool(name="check_techniques", description="Keep valid ATT&CK technique ids; replace revoked ones; drop the rest.",
                  input_model=CheckTechniquesInput, output_model=CheckTechniquesOutput, for_agents=True)(
        check_techniques_with(attack or default_catalog()))
    registry.tool(name="coverage_report",
                  description="Turns a for_each that judged each behaviour against catalog candidates into a coverage "
                              "report: verdicts checked against the rules shown, and a roll-up by technique.",
                  input_model=CoverageReportInput, output_model=CoverageReport)(coverage_report)
    if catalog is not None:
        registry.tool(name="catalog_candidates",
                      description="Detection catalog rules for some ATT&CK techniques (exact, parent or sub-technique) "
                                  "and for a description (title and query text).",
                      input_model=CatalogCandidatesInput, output_model=CatalogCandidatesOutput, for_agents=True)(
            catalog_candidates_with(catalog))
