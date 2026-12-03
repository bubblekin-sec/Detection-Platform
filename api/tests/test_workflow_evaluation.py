"""The coverage judge's evaluation set: its cases are sound, and `cli eval-coverage` queues, waits and scores."""

from pathlib import Path

import pytest
from sqlalchemy import text

from app import cli, worker
from app.llm.client import LLMError
from app.config import Settings
from tests.fakes import ScriptedLLM
from tests.test_workflow_skills_api import seed
from tests.test_workflows_api import run_worker_once
from workflow_engine import ToolContext
from workflow_engine.attack import default_catalog
from workflow_engine.builtin_tools import CatalogCandidatesInput, catalog_candidates_with
from workflow_engine.catalog import load_json_catalog
from app.workflows.evaluation import load_cases, score

ARTICLES = Path(__file__).parent / "fixtures" / "articles"
CASES = load_cases()


@pytest.mark.parametrize("case", CASES, ids=[case.id for case in CASES])
def test_each_case_quotes_its_article_and_its_expected_rules_are_among_the_candidates(case):
    article = (ARTICLES / case.article).read_text(encoding="utf-8")
    assert case.behaviour["quote"] in article
    assert case.expected in ("covered", "partially_covered", "not_covered")
    assert bool(case.expected_rules) == (case.expected != "not_covered")
    # The judge can only cite rules the catalog search shows it, with the limit the evaluation workflow uses.
    search = catalog_candidates_with(load_json_catalog(Settings().workflow_catalog_path, attack=default_catalog()))
    shown = search(CatalogCandidatesInput(techniques=case.behaviour["techniques"], text=case.behaviour["summary"], limit=8,
                                           technique_limit=40),
                   ToolContext(run_id=0, step_id="candidates"))
    assert set(case.expected_rules) <= {candidate.id for candidate in shown.candidates}


def test_the_cases_cover_every_verdict_and_both_query_languages():
    assert {case.expected for case in CASES} == {"covered", "partially_covered", "not_covered"}
    assert len({case.id for case in CASES}) == len(CASES)
    catalog = {entry.id: entry for entry in load_json_catalog(Settings().workflow_catalog_path).entries}
    assert {catalog[rule].query_language for case in CASES for rule in case.expected_rules} == {"kql", "xql"}


def test_scoring_counts_agreement_over_assessed_cases_only():
    cases = CASES[:3]
    report = {"behaviours": [
        {"index": 0, "verdict": cases[0].expected, "rules": [{"id": r} for r in cases[0].expected_rules], "reason": "ok"},
        {"index": 1, "verdict": "not_covered", "rules": [], "reason": "wrong"},
        {"index": 2, "verdict": "not_assessed", "rules": [], "reason": "failed"},
    ]}
    evaluation = score(cases, report)
    assert evaluation.agreement == 0.5
    assert [r.agrees for r in evaluation.results] == [True, False, False]


def test_the_command_queues_one_run_the_worker_executes_and_scores_it(db_session, monkeypatch, test_settings, capsys):
    seed(db_session, test_settings)
    chosen = ["lantern-rundll32-public", "copper-curl-download"]
    llm = ScriptedLLM()
    llm.queue("JudgeCoverageOutput",
              {"verdict": "covered", "reason": "matches", "rules": [{"id": "DET-0005", "coverage": "full", "reason": "path"}]},
              {"verdict": "partially_covered", "reason": "maybe", "rules": [{"id": "DET-0008", "coverage": "partial", "reason": "x"}]})
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: llm)
    monkeypatch.setenv("DATABASE_URL", test_settings.database_url)

    assert cli.main(["eval-coverage", "--no-wait", *[arg for case in chosen for arg in ("--case", case)]]) == 0
    run_id = int(capsys.readouterr().out.split("Queued evaluation run ")[1].split()[0])
    run_worker_once(monkeypatch, test_settings)
    assert cli.main(["eval-coverage", "--run", str(run_id)]) == 0

    out = capsys.readouterr().out
    assert f"run {run_id}: 2 cases" in out
    assert "Agreement: 1 of 2 assessed cases (50%)." in out
    assert "copper-curl-download: expected not_covered, judged partially_covered citing DET-0008. maybe" in out


def test_both_judges_are_queued_run_by_the_worker_and_compared(db_session, monkeypatch, test_settings, capsys):
    seed(db_session, test_settings)
    llm = ScriptedLLM()
    llm.queue("JudgeCoverageOutput", {"verdict": "partially_covered", "reason": "maybe",
                                      "rules": [{"id": "DET-0008", "coverage": "partial", "reason": "x"}]})
    llm.queue_tool_turns([("catalog_candidates", {"text": "curl.exe download", "limit": 8, "technique_limit": 20})],
                         {"verdict": "not_covered", "reason": "Nothing watches curl.", "rules": []})
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: llm)
    monkeypatch.setenv("DATABASE_URL", test_settings.database_url)

    assert cli.main(["eval-coverage", "--judge", "both", "--no-wait", "--case", "copper-curl-download"]) == 0
    out = capsys.readouterr().out
    fixed_run = int(out.split("Queued evaluation run ")[1].split()[0])
    agent_run = int(out.split("Queued evaluation run ")[2].split()[0])
    assert f"Queued evaluation run {agent_run} (agent judge) over 1 cases." in out
    run_worker_once(monkeypatch, test_settings)
    run_worker_once(monkeypatch, test_settings)

    assert cli.main(["eval-coverage", "--run", str(agent_run), "--run", str(fixed_run)]) == 0
    out = capsys.readouterr().out
    assert f"Coverage judge evaluation (agent judge), run {agent_run}: 1 cases, 2200 tokens." in out
    assert "agreement  fixed 0 of 1, agent 1 of 1" in out
    assert "copper-curl-download: expected not_covered; fixed partially_covered, agent not_covered*" in out
    agent_calls = [call for call in llm.calls if "tools" in call]
    assert [call["tools"] for call in agent_calls] == [["catalog_candidates"]] * 2


def test_two_runs_of_the_same_judge_are_not_compared(db_session, monkeypatch, test_settings, capsys):
    seed(db_session, test_settings)
    monkeypatch.setenv("DATABASE_URL", test_settings.database_url)
    assert cli.main(["eval-coverage", "--no-wait", "--case", "lantern-nltest"]) == 0
    assert cli.main(["eval-coverage", "--no-wait", "--case", "lantern-nltest"]) == 0
    first, second = (int(part.split()[0]) for part in capsys.readouterr().out.split("Queued evaluation run ")[1:])
    db_session.execute(text("UPDATE wf_runs SET status = 'cancelled' WHERE id IN (:a, :b)"), {"a": first, "b": second})
    db_session.commit()

    assert cli.main(["eval-coverage", "--run", str(first), "--run", str(second)]) == 2
    assert "used the same judge" in capsys.readouterr().err


def test_without_the_agent_judge_skill_neither_judge_is_queued(db_session, monkeypatch, test_settings, capsys):
    seed(db_session, test_settings)
    db_session.execute(text("DELETE FROM wf_definition_versions WHERE definition_id IN "
                            "(SELECT id FROM wf_definitions WHERE slug = 'judge-coverage-agent')"))
    db_session.execute(text("DELETE FROM wf_definitions WHERE slug = 'judge-coverage-agent'"))
    db_session.commit()
    monkeypatch.setenv("DATABASE_URL", test_settings.database_url)

    assert cli.main(["eval-coverage", "--judge", "both", "--no-wait"]) == 2
    assert "Cannot queue the evaluation:" in capsys.readouterr().err
    assert db_session.execute(text("SELECT count(*) FROM wf_runs")).scalar() == 0


def test_the_comparison_leaves_unassessed_cases_out_of_agreement():
    from app.workflows.evaluation import format_comparison
    cases = CASES[:2]
    judged = {"behaviours": [{"index": i, "verdict": case.expected, "rules": [{"id": r} for r in case.expected_rules]}
                             for i, case in enumerate(cases)]}
    refused = {"behaviours": [judged["behaviours"][0], {"index": 1, "verdict": "not_assessed", "rules": []}]}

    out = format_comparison((score(cases, judged), 100), (score(cases, refused), 300))

    assert "agreement  fixed 2 of 2, agent 1 of 1 (1 not assessed)" in out
    assert f"{cases[1].id}: expected {cases[1].expected}; fixed {cases[1].expected}*, agent not_assessed" in out
    assert "left out of agreement" in out


def test_an_unknown_case_is_refused_before_anything_is_queued(db_session, monkeypatch, test_settings, capsys):
    monkeypatch.setenv("DATABASE_URL", test_settings.database_url)
    assert cli.main(["eval-coverage", "--case", "nope"]) == 2
    assert "unknown case ids: nope" in capsys.readouterr().err


def test_an_evaluation_where_no_case_was_judged_exits_1(db_session, monkeypatch, test_settings, capsys):
    seed(db_session, test_settings)
    llm = ScriptedLLM()
    llm.queue("JudgeCoverageOutput", LLMError("The model is overloaded."))
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: llm)
    monkeypatch.setenv("DATABASE_URL", test_settings.database_url)

    assert cli.main(["eval-coverage", "--no-wait", "--case", "lantern-nltest"]) == 0
    run_id = int(capsys.readouterr().out.split("Queued evaluation run ")[1].split()[0])
    run_worker_once(monkeypatch, test_settings)

    assert cli.main(["eval-coverage", "--run", str(run_id)]) == 1
    out = capsys.readouterr().out
    assert "No case was assessed." in out
    assert f"Retry failed steps at /workflow-runs/{run_id}" in out


def test_without_the_judge_skill_nothing_is_queued_and_it_says_why(db_session, monkeypatch, test_settings, capsys):
    monkeypatch.setenv("DATABASE_URL", test_settings.database_url)
    assert cli.main(["eval-coverage", "--no-wait"]) == 2
    assert "Cannot queue the evaluation:" in capsys.readouterr().err


def test_the_seeded_and_evaluation_searches_never_give_the_judge_more_candidates_than_it_accepts():
    import json

    from app.workflows.evaluation import eval_workflow
    seeds = Path(__file__).parents[1] / "app" / "workflows" / "seed"
    limit = json.loads((seeds / "judge-coverage.skill.json").read_text(encoding="utf-8"))["input_schema"]["properties"][
        "candidates"]["maxItems"]
    for document in (json.loads((seeds / "article-coverage.workflow.json").read_text(encoding="utf-8")), eval_workflow(50),
                     eval_workflow(50, "agent")):
        search = next(step for step in document["steps"] if step["type"] == "for_each")["steps"][0]["input"]
        assert search["technique_limit"] + search["limit"] <= limit


def test_the_agent_evaluation_budget_covers_every_case_reaching_its_step_limit():
    """A spent run budget stops the run before its report, losing every judged case; the per-case limit can't."""
    import json

    from app.workflows.evaluation import eval_workflow
    skill = json.loads((Path(__file__).parents[1] / "app" / "workflows" / "seed" / "judge-coverage-agent.skill.json")
                       .read_text(encoding="utf-8"))
    assert len(CASES) * skill["limits"]["max_step_tokens"] <= eval_workflow(50, "agent")["limits"]["token_budget"]
