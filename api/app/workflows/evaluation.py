"""The coverage judge's evaluation set: synthetic behaviours with the verdicts a detection engineer would give.

`cli eval-coverage` saves the `coverage-eval` workflow (catalog search, the latest `judge-coverage` skill and
`coverage_report`, per case) and queues one run over the cases. A worker executes it with the configured model, as
it would any run, so this costs money and needs a running worker. The command then compares the checked verdicts
(what people see in the report) with the expected ones.

Cases live in eval/coverage-cases.json; their quotes come from the synthetic articles in tests/fixtures/articles/.
"""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from workflow_engine import Caps, ToolRegistry, validate_run_input, validate_workflow
from workflow_engine.coverage import VERDICTS
from workflow_engine.store import latest_skill, queue_run, save_workflow

CASES_PATH = Path(__file__).parent / "eval" / "coverage-cases.json"
EVAL_WORKFLOW = "coverage-eval"


@dataclass(frozen=True)
class Case:
    id: str
    article: str
    behaviour: dict[str, Any]
    expected: str
    expected_rules: list[str]


def load_cases(path: Path = CASES_PATH, only: list[str] | None = None) -> list[Case]:
    cases = [Case(**raw) for raw in json.loads(path.read_text(encoding="utf-8"))["cases"]]
    if only:
        unknown = sorted(set(only) - {case.id for case in cases})
        if unknown:
            raise ValueError(f"unknown case ids: {', '.join(unknown)}")
        cases = [case for case in cases if case.id in only]
    return cases


def eval_workflow(max_items: int) -> dict[str, Any]:
    return {
        "kind": "workflow", "slug": EVAL_WORKFLOW, "name": "Coverage judge evaluation",
        "description": "Judges the evaluation set's behaviours against the catalog (app/workflows/evaluation.py). "
                       "Started by `cli eval-coverage`.",
        "inputs": [{"name": "behaviours", "type": "array", "description": "The cases' behaviours, in case order."}],
        "limits": {"token_budget": 400_000},
        "steps": [
            {"id": "assess", "type": "for_each", "items": "$input.behaviours", "max_items": max_items, "steps": [
                {"id": "candidates", "type": "tool", "tool": "catalog_candidates",
                 "input": {"techniques": "$item.techniques", "text": "$item.summary", "limit": 8,
                           "technique_limit": 40}},
                {"id": "judge", "type": "skill", "skill": "judge-coverage",
                 "input": {"behaviour": "$item", "candidates": "$steps.candidates.output.candidates"}},
            ]},
            {"id": "report", "type": "tool", "tool": "coverage_report", "input": {"assessment": "$steps.assess.output"}},
        ],
    }


def queue_evaluation(session: Session, registry: ToolRegistry, caps: Caps, author: str, cases: list[Case]) -> int:
    """Save the evaluation workflow (a new version only when it changed) and queue a run over `cases`."""
    document = eval_workflow(max_items=caps.max_items)  # fixed, so a subset of cases doesn't save a new version
    definition = validate_workflow(document, registry, caps, skills=lambda slug: latest_skill(session, slug))
    now = datetime.now(UTC)
    version, _ = save_workflow(session, definition, author, now)
    run_input = validate_run_input(definition, {"behaviours": [case.behaviour for case in cases]})
    budget = min(definition.limits.token_budget, caps.max_token_budget)
    return queue_run(session, version, run_input, started_by=author, token_budget=budget, now=now).id


@dataclass
class CaseResult:
    case: Case
    verdict: str
    rules: list[str]
    reason: str | None

    @property
    def agrees(self) -> bool:
        return self.verdict == self.case.expected

    @property
    def missing_rules(self) -> list[str]:
        """Expected covering rules the judge didn't cite (only meaningful when it agrees on the verdict)."""
        return [rule for rule in self.case.expected_rules if rule not in self.rules]


@dataclass
class Evaluation:
    results: list[CaseResult]
    confusion: dict[tuple[str, str], int] = field(default_factory=dict)  # (expected, got) -> count

    @property
    def assessed(self) -> list[CaseResult]:
        return [result for result in self.results if result.verdict != "not_assessed"]

    @property
    def agreement(self) -> float | None:
        assessed = self.assessed
        return sum(result.agrees for result in assessed) / len(assessed) if assessed else None


def score(cases: list[Case], report: dict[str, Any]) -> Evaluation:
    """Compare a coverage report (one behaviour per case, in case order) with the expected verdicts."""
    behaviours = {b["index"]: b for b in report.get("behaviours", [])}
    results = []
    for index, case in enumerate(cases):
        judged = behaviours.get(index, {})
        results.append(CaseResult(case=case, verdict=judged.get("verdict", "not_assessed"),
                                  rules=[rule["id"] for rule in judged.get("rules", [])], reason=judged.get("reason")))
    evaluation = Evaluation(results)
    for result in results:
        key = (result.case.expected, result.verdict)
        evaluation.confusion[key] = evaluation.confusion.get(key, 0) + 1
    return evaluation


def format_evaluation(evaluation: Evaluation, run_id: int, tokens_used: int) -> str:
    assessed = evaluation.assessed
    agreement = evaluation.agreement
    lines = [f"Coverage judge evaluation, run {run_id}: {len(evaluation.results)} cases, {tokens_used} tokens."]
    if agreement is None:
        lines.append("No case was assessed.")
    else:
        agreed = sum(result.agrees for result in assessed)
        lines.append(f"Agreement: {agreed} of {len(assessed)} assessed cases ({agreement:.0%}).")
    not_assessed = len(evaluation.results) - len(assessed)
    if not_assessed:
        lines.append(f"Not assessed: {not_assessed}. Retry its failed steps (Retry failed steps at /workflow-runs/{run_id}, "
                     f"or POST /api/workflow-runs/{run_id}/rerun), then score the new run with --run.")
    lines.append("")
    lines.append("Expected \\ judged      " + "  ".join(f"{v[:13]:>13}" for v in VERDICTS))
    for expected in VERDICTS[:3]:
        counts = [evaluation.confusion.get((expected, got), 0) for got in VERDICTS]
        lines.append(f"{expected:<22}" + "  ".join(f"{count:>13}" for count in counts))
    disagreements = [result for result in assessed if not result.agrees]
    missing = [result for result in assessed if result.agrees and result.missing_rules]
    if disagreements:
        lines.append("")
        lines.append("Disagreements:")
        for result in disagreements:
            lines.append(f"  {result.case.id}: expected {result.case.expected}, judged {result.verdict}"
                         f" citing {', '.join(result.rules) or 'no rules'}. {result.reason or ''}".rstrip())
    if missing:
        lines.append("")
        lines.append("Agreed, but without an expected rule:")
        for result in missing:
            lines.append(f"  {result.case.id}: did not cite {', '.join(result.missing_rules)}")
    return "\n".join(lines)
