"""The coverage judge's evaluation set: synthetic behaviours with the verdicts a detection engineer would give.

`cli eval-coverage` saves the `coverage-eval` workflow (catalog search, the latest `judge-coverage` skill and
`coverage_report`, per case) and queues one run over the cases. A worker executes it with the configured model, as
it would any run, so this costs money and needs a running worker. The command then compares the checked verdicts
(what people see in the report) with the expected ones.

`--judge agent` runs `coverage-eval-agent` instead: the same search, then the `judge-coverage-agent` skill as an agent
step, which may search the catalog again before deciding. `--judge both` queues the two and compares them.

Cases live in eval/coverage-cases.json; their quotes come from the synthetic articles in tests/fixtures/articles/.
"""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from workflow_engine import Caps, Invalid, ToolRegistry, validate_workflow
from workflow_engine.coverage import VERDICTS
from workflow_engine.store import is_archived, latest_skill, save_workflow
from workflow_engine.triggers import queue_checked_run

CASES_PATH = Path(__file__).parent / "eval" / "coverage-cases.json"
EVAL_WORKFLOWS = {"fixed": "coverage-eval", "agent": "coverage-eval-agent"}
JUDGE_OF = {slug: judge for judge, slug in EVAL_WORKFLOWS.items()}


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


def eval_workflow(max_items: int, judge: str = "fixed") -> dict[str, Any]:
    judging: dict[str, Any] = {"id": "judge", "type": "skill", "skill": "judge-coverage",
                               "input": {"behaviour": "$item", "candidates": "$steps.candidates.output.candidates"}}
    if judge == "fixed":
        return {
            "kind": "workflow", "slug": EVAL_WORKFLOWS[judge], "name": "Coverage judge evaluation",
            "description": "Judges the evaluation set's behaviours against the catalog (app/workflows/evaluation.py). "
                           "Started by `cli eval-coverage`.",
            "inputs": [{"name": "behaviours", "type": "array", "description": "The cases' behaviours, in case order."}],
            "limits": {"token_budget": 400_000},
            "steps": _eval_steps(max_items, judging),
        }
    return {
        "kind": "workflow", "slug": EVAL_WORKFLOWS[judge], "name": "Coverage judge evaluation (agent judge)",
        "description": "Judges the evaluation set's behaviours with the judge-coverage-agent skill, which may search "
                       "the catalog itself (app/workflows/evaluation.py). Started by `cli eval-coverage --judge agent`.",
        "inputs": [{"name": "behaviours", "type": "array", "description": "The cases' behaviours, in case order."}],
        "limits": {"token_budget": 1_000_000},  # each case may take several turns; the platform cap still applies
        "steps": _eval_steps(max_items, {**judging, "type": "agent", "skill": "judge-coverage-agent"}),
    }


def _eval_steps(max_items: int, judging: dict[str, Any]) -> list[dict[str, Any]]:
    return [
            {"id": "assess", "type": "for_each", "items": "$input.behaviours", "max_items": max_items, "steps": [
                {"id": "candidates", "type": "tool", "tool": "catalog_candidates",
                 "input": {"techniques": "$item.techniques", "text": "$item.summary", "limit": 8,
                           "technique_limit": 40}},
                judging,
            ]},
            {"id": "report", "type": "tool", "tool": "coverage_report", "input": {"assessment": "$steps.assess.output"}},
        ]


def queue_evaluation(session: Session, registry: ToolRegistry, caps: Caps, author: str, cases: list[Case],
                     judges: tuple[str, ...] = ("fixed",)) -> list[int]:
    """Save each judge's evaluation workflow (a new version only when it changed) and queue a run over `cases`, in
    `judges` order. Every workflow is validated before anything is queued, so a missing judge skill queues nothing."""
    now = datetime.now(UTC)
    definitions = [  # max_items fixed, so a subset of cases doesn't save a new version
        validate_workflow(eval_workflow(max_items=caps.max_items, judge=judge), registry, caps,
                          skills=lambda slug: latest_skill(session, slug))
        for judge in judges
    ]
    archived = [definition.slug for definition in definitions if is_archived(session, "workflow", definition.slug)]
    if archived:
        raise Invalid([f"{', '.join(archived)}: archived; restore to run the evaluation"])
    run_ids = []
    for definition in definitions:
        version, _ = save_workflow(session, definition, author, now)
        run_ids.append(queue_checked_run(
            session, version, {"behaviours": [case.behaviour for case in cases]}, registry,
            max_budget=caps.max_token_budget, started_by=author, now=now).id)
    return run_ids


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


def format_evaluation(evaluation: Evaluation, run_id: int, tokens_used: int, judge: str = "fixed") -> str:
    assessed = evaluation.assessed
    agreement = evaluation.agreement
    title = "Coverage judge evaluation" if judge == "fixed" else "Coverage judge evaluation (agent judge)"
    lines = [f"{title}, run {run_id}: {len(evaluation.results)} cases, {tokens_used} tokens."]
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


def format_comparison(fixed: tuple[Evaluation, int], agent: tuple[Evaluation, int]) -> str:
    """The fixed and agent judges side by side: agreement, tokens, and the cases where their verdicts differ."""
    def agreement(evaluation: Evaluation) -> str:
        assessed = evaluation.assessed
        agreed = sum(result.agrees for result in assessed)
        missing = len(evaluation.results) - len(assessed)
        text = f"{agreed} of {len(assessed)}" if assessed else "none assessed"
        return text + (f" ({missing} not assessed)" if missing and assessed else "")

    (fixed_eval, fixed_tokens), (agent_eval, agent_tokens) = fixed, agent
    lines = ["Fixed judge against agent judge:",
             f"  agreement  fixed {agreement(fixed_eval)}, agent {agreement(agent_eval)}",
             f"  tokens     fixed {fixed_tokens}, agent {agent_tokens}"]
    by_case = {result.case.id: result for result in agent_eval.results}
    differ = [(result, by_case[result.case.id]) for result in fixed_eval.results
              if result.case.id in by_case and result.verdict != by_case[result.case.id].verdict]
    if differ:
        lines.append("Cases judged differently (* agrees with the expected verdict):")
        for mine, theirs in differ:
            lines.append(f"  {mine.case.id}: expected {mine.case.expected}; fixed {mine.verdict}{'*' * mine.agrees}, "
                         f"agent {theirs.verdict}{'*' * theirs.agrees}")
    else:
        lines.append("Both judges gave every case the same verdict.")
    if len(fixed_eval.assessed) < len(fixed_eval.results) or len(agent_eval.assessed) < len(agent_eval.results):
        lines.append("Cases not assessed (a failed or refused judge call) are left out of agreement, not counted as "
                     "disagreements. The fixed judge's calls fall back to another model on a refusal; the agent's "
                     "turns do not.")
    return "\n".join(lines)
