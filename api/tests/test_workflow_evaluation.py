"""The coverage judge's evaluation set: its cases are sound, and `cli eval-coverage` queues, waits and scores."""

from pathlib import Path

import pytest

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
    for document in (json.loads((seeds / "article-coverage.workflow.json").read_text(encoding="utf-8")), eval_workflow(50)):
        search = next(step for step in document["steps"] if step["type"] == "for_each")["steps"][0]["input"]
        assert search["technique_limit"] + search["limit"] <= limit
