"""coverage_report: judged behaviours checked against the rules the judge was shown, and rolled up by technique."""

from workflow_engine.coverage import CoverageReportInput, coverage_report
from workflow_engine.registry import ToolContext

RULES = {
    "R1": {"id": "R1", "title": "Rule one", "techniques": ["T1059.001"], "query_language": "kql", "query": "q1"},
    "R2": {"id": "R2", "title": "Rule two", "techniques": ["T1105"], "query_language": "xql", "query": "q2"},
}


def item(index, techniques, judge=None, *, shown=("R1", "R2"), status="succeeded", error=None):
    outputs = {"candidates": {"candidates": [RULES[i] for i in shown]}}
    if judge is not None:
        outputs["judge"] = judge
    return {"index": index, "item": {"summary": f"b{index}", "quote": f"q{index}", "techniques": techniques,
                                     "platform": "windows"},
            "status": status, "error": error, "outputs": outputs}


def verdict(said, *rules):
    return {"verdict": said, "reason": "because", "rules": [{"id": i, "coverage": c, "reason": "r"} for i, c in rules]}


def report(*items):
    return coverage_report(CoverageReportInput(assessment={"items": list(items)}), ToolContext(run_id=1, step_id="report"))


def test_a_verdict_must_be_backed_by_the_rules_it_cites():
    result = report(
        item(0, ["T1059.001"], verdict("covered", ("R1", "full"))),
        item(1, ["T1059.001"], verdict("covered", ("R1", "partial"))),
        item(2, ["T1059.001"], verdict("partially_covered")),
        item(3, ["T1059.001"], verdict("covered", ("R9", "full")), shown=("R1",)),
        item(4, ["T1059.001"], verdict("not_covered")),
    )
    assert [(b.verdict, b.adjusted) for b in result.behaviours] == [
        ("covered", None),
        ("partially_covered", "Judged covered, but no rule it cited covers it fully."),
        ("not_covered", "Judged partially covered, but it cited no rule that covers it."),
        ("not_covered", "Judged covered, but it cited no rule that covers it (rules it cited were not among the "
                        "candidates it was shown)."),
        ("not_covered", None),
    ]
    assert result.behaviours[3].dropped_rules == ["R9"]
    assert result.counts == {"covered": 1, "partially_covered": 1, "not_covered": 3, "not_assessed": 0}


def test_cited_rules_carry_their_catalog_details_once():
    (behaviour,) = report(item(0, ["T1105"], verdict("covered", ("R2", "full"), ("R2", "partial")))).behaviours
    assert [(r.id, r.title, r.query_language, r.coverage) for r in behaviour.rules] == [("R2", "Rule two", "xql", "full")]
    assert behaviour.candidates == 2


def test_an_agent_judge_may_also_cite_rules_its_own_successful_searches_showed_it():
    """An agent judge (an agent step) can search the catalog itself; what a call returned counts as shown to it, but
    not what a refused or failed call asked for."""
    searched = {"turns": 3, "stop": "answered", "calls": [
        {"turn": 1, "tool": "catalog_candidates", "input": {"text": "x"}, "status": "ok",
         "output": {"candidates": [RULES["R2"]]}},
        {"turn": 2, "tool": "catalog_candidates", "input": {"text": "y"}, "status": "error", "error": "no catalog"},
    ]}
    entry = item(0, ["T1105"], verdict("covered", ("R2", "full"), ("R3", "partial")), shown=("R1",))
    entry["traces"] = {"judge": searched}

    (behaviour,) = report(entry).behaviours

    assert (behaviour.verdict, [rule.id for rule in behaviour.rules], behaviour.dropped_rules) == ("covered", ["R2"], ["R3"])
    assert behaviour.candidates == 2


def test_failed_items_are_not_assessed_with_their_error():
    (behaviour,) = report(item(0, ["T1105"], status="failed", error="Step 'judge' failed: refused")).behaviours
    assert (behaviour.verdict, behaviour.reason, behaviour.rules) == ("not_assessed", "Step 'judge' failed: refused", [])


def test_techniques_roll_up_from_the_assessed_behaviours_tagged_with_them():
    result = report(
        item(0, ["T1059.001", "T1105"], verdict("covered", ("R1", "full"))),
        item(1, ["T1059.001"], verdict("not_covered")),
        item(2, ["T1105"], verdict("covered", ("R2", "full"))),
        item(3, ["T1105"], status="failed", error="x"),
        item(4, ["T1003"], status="failed", error="x"),
        item(5, ["T1218"], verdict("not_covered")),
    )
    assert [(t.id, t.verdict, t.behaviours, t.unassessed, t.rules) for t in result.techniques] == [
        ("T1003", "not_assessed", [4], 1, []),
        ("T1059.001", "partially_covered", [0, 1], 0, ["R1"]),
        ("T1105", "covered", [0, 2, 3], 1, ["R1", "R2"]),  # the unassessed behaviour is counted, not judged
        ("T1218", "not_covered", [5], 0, []),
    ]


def test_an_empty_assessment_is_an_empty_report():
    result = report()
    assert (result.behaviours, result.techniques) == ([], [])
    assert set(result.counts.values()) == {0}
