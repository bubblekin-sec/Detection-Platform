"""The coverage report: what a detection catalog covers of an article's behaviours, checked and rolled up.

`coverage_report` (a built-in tool) reads the output of a for_each that ran, per behaviour, a catalog search step
and a judging skill step. It never asks a model anything; it checks what the judge said against what the judge was
shown, so the report only names rules that exist:

- A cited rule id that was not among that behaviour's candidates is dropped and listed under `dropped_rules`. When
  the judge is an agent step, the candidates its own successful tool calls returned (any output with a `candidates`
  list, such as `catalog_candidates`) count as shown too; the item's `traces` record them.
- The verdict must be backed by the rules that remain: `covered` needs a rule judged to cover it fully, and
  `partially_covered` needs at least one rule. Otherwise the verdict is lowered (covered to partially_covered or
  not_covered, partially_covered to not_covered) and `adjusted` says why.
- An item whose steps failed, or that has no judgement, is `not_assessed` with its error.

Techniques roll up from the behaviours tagged with them: `covered` when every assessed behaviour is covered,
`not_covered` when none is even partly covered, `partially_covered` otherwise, and `not_assessed` when none of them
was assessed. `unassessed` says how many behaviours a verdict leaves out.
"""

from typing import Any, Literal

from pydantic import BaseModel, Field

from workflow_engine.registry import ToolContext

Verdict = Literal["covered", "partially_covered", "not_covered", "not_assessed"]
VERDICTS: tuple[Verdict, ...] = ("covered", "partially_covered", "not_covered", "not_assessed")


class CoverageReportInput(BaseModel):
    assessment: dict[str, Any] = Field(description="The output of the for_each that judged each behaviour.")
    candidates_step: str = Field(default="candidates", description="The sub-step that searched the catalog.")
    judge_step: str = Field(default="judge", description="The sub-step that judged coverage.")


class CoveringRule(BaseModel):
    id: str
    title: str
    query_language: str
    techniques: list[str]
    coverage: Literal["full", "partial"]
    reason: str


class BehaviourCoverage(BaseModel):
    index: int
    summary: str
    quote: str
    techniques: list[str]
    platform: str | None
    verdict: Verdict
    reason: str | None  # the judge's reason, or why it was not assessed
    rules: list[CoveringRule]
    candidates: int  # how many catalog rules the judge was shown
    dropped_rules: list[str]  # ids the judge cited that it had not been shown
    adjusted: str | None  # why the judge's verdict was lowered, if it was


class TechniqueCoverage(BaseModel):
    id: str
    verdict: Verdict
    behaviours: list[int]  # indexes into `behaviours`
    unassessed: int  # how many of them were not assessed (and so don't count towards the verdict)
    rules: list[str]  # rule ids covering any of those behaviours, fully or partly


class CoverageReport(BaseModel):
    behaviours: list[BehaviourCoverage]
    techniques: list[TechniqueCoverage]
    counts: dict[str, int]  # behaviours per verdict, every verdict present


def coverage_report(given: CoverageReportInput, context: ToolContext) -> CoverageReport:
    behaviours = [_behaviour(item, given) for item in given.assessment.get("items") or []]
    return CoverageReport(
        behaviours=behaviours,
        techniques=_techniques(behaviours),
        counts={verdict: sum(1 for b in behaviours if b.verdict == verdict) for verdict in VERDICTS},
    )


def _behaviour(entry: dict[str, Any], given: CoverageReportInput) -> BehaviourCoverage:
    item = entry.get("item") if isinstance(entry.get("item"), dict) else {}
    outputs = entry.get("outputs") or {}
    shown = {c["id"]: c for c in (outputs.get(given.candidates_step) or {}).get("candidates", []) if "id" in c}
    for c in _searched(entry, given.judge_step):
        shown.setdefault(c["id"], c)
    judged = outputs.get(given.judge_step)
    base = dict(
        index=entry.get("index", 0), summary=str(item.get("summary", "")), quote=str(item.get("quote", "")),
        techniques=[t for t in item.get("techniques") or [] if isinstance(t, str)],
        platform=item.get("platform") if isinstance(item.get("platform"), str) else None, candidates=len(shown),
    )
    if entry.get("status") != "succeeded" or not isinstance(judged, dict):
        reason = entry.get("error") or "No judgement was recorded for this behaviour."
        return BehaviourCoverage(**base, verdict="not_assessed", reason=reason, rules=[], dropped_rules=[], adjusted=None)
    rules, dropped = [], []
    for cited in judged.get("rules") or []:
        rule = shown.get(cited.get("id"))
        if rule is None:
            dropped.append(str(cited.get("id")))
            continue
        if any(existing.id == rule["id"] for existing in rules):
            continue
        rules.append(CoveringRule(id=rule["id"], title=rule.get("title", ""), query_language=rule.get("query_language", ""),
                                  techniques=rule.get("techniques", []),
                                  coverage="full" if cited.get("coverage") == "full" else "partial",
                                  reason=str(cited.get("reason", ""))))
    verdict, adjusted = _checked_verdict(judged.get("verdict"), rules, dropped)
    return BehaviourCoverage(**base, verdict=verdict, reason=judged.get("reason"), rules=rules, dropped_rules=dropped,
                             adjusted=adjusted)


def _searched(entry: dict[str, Any], judge_step: str) -> list[dict[str, Any]]:
    """Candidates an agent judge found itself: those in the output of its successful tool calls."""
    trace = (entry.get("traces") or {}).get(judge_step)
    calls = trace.get("calls") if isinstance(trace, dict) else None
    found = []
    for call in calls if isinstance(calls, list) else []:
        output = call.get("output") if isinstance(call, dict) and call.get("status") == "ok" else None
        candidates = output.get("candidates") if isinstance(output, dict) else None
        found += [c for c in candidates if isinstance(c, dict) and "id" in c] if isinstance(candidates, list) else []
    return found


def _checked_verdict(said: Any, rules: list[CoveringRule], dropped: list[str]) -> tuple[Verdict, str | None]:
    why_missing = " (rules it cited were not among the candidates it was shown)" if dropped else ""
    if said == "covered":
        if any(rule.coverage == "full" for rule in rules):
            return "covered", None
        if rules:
            return "partially_covered", f"Judged covered, but no rule it cited covers it fully{why_missing}."
        return "not_covered", f"Judged covered, but it cited no rule that covers it{why_missing}."
    if said == "partially_covered":
        if rules:
            return "partially_covered", None
        return "not_covered", f"Judged partially covered, but it cited no rule that covers it{why_missing}."
    if said == "not_covered":
        return "not_covered", None
    return "not_assessed", f"The judge returned an unknown verdict ({said!r})."


def _techniques(behaviours: list[BehaviourCoverage]) -> list[TechniqueCoverage]:
    by_technique: dict[str, list[BehaviourCoverage]] = {}
    for behaviour in behaviours:
        for technique in behaviour.techniques:
            by_technique.setdefault(technique, []).append(behaviour)
    rolled = []
    for technique in sorted(by_technique):
        group = by_technique[technique]
        assessed = [b.verdict for b in group if b.verdict != "not_assessed"]
        if not assessed:
            verdict: Verdict = "not_assessed"
        elif all(v == "covered" for v in assessed):
            verdict = "covered"
        elif all(v == "not_covered" for v in assessed):
            verdict = "not_covered"
        else:
            verdict = "partially_covered"
        rules = list(dict.fromkeys(rule.id for b in group for rule in b.rules))
        rolled.append(TechniqueCoverage(id=technique, verdict=verdict, behaviours=[b.index for b in group],
                                        unassessed=len(group) - len(assessed), rules=rules))
    return rolled
