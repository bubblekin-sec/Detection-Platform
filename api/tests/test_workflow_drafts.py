"""Drafting rules for coverage gaps: the Sigma tools, the attack tags, and the review-queue sink (app/workflows/drafts.py)."""

import pytest
import yaml
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.models import Article, DetectionRule, Source
from app.workflows import build_registry
from tests.helpers import coverage_run
from workflow_engine import ToolContext, ToolError

SIGMA = """title: Curl downloads to a public folder
logsource:
  category: process_creation
  product: windows
detection:
  selection:
    Image|endswith: '\\\\curl.exe'
    CommandLine|contains: '\\\\Users\\\\Public\\\\'
  condition: selection
tags:
  - attack.t9999
  - attack.command_and_control
level: high
"""
GAP = {"index": 4, "summary": "curl.exe downloads an executable to C:\\Users\\Public", "quote": "curl.exe -s -o x",
       "techniques": ["T1105", "T1562.001"], "platform": "windows", "verdict": "not_covered", "reason": "Nothing watches curl.",
       # report fields the tool ignores
       "rules": [], "candidates": 3, "dropped_rules": [], "adjusted": None}


@pytest.fixture
def tools(db_session, test_settings):
    factory = sessionmaker(db_session.get_bind())
    registry = build_registry(factory, test_settings)
    source = Source(slug="ex", name="Example", url="https://r.example.com/", rss_url="https://r.example.com/feed",
                    active=True, check_frequency_seconds=3600, config={}, origin="user")
    db_session.add(source)
    db_session.flush()
    article = Article(source_id=source.id, url="https://r.example.com/copper", title="Copper Kite",
                      content_text="x" * 600, content_hash="h-copper", word_count=100)
    db_session.add(article)
    db_session.commit()
    run_id = coverage_run(db_session, article.id)

    def call(name, given, *, run=run_id, step="save"):
        tool = registry.get(name)
        return tool.run(tool.input_model.model_validate(given), ToolContext(run_id=run, step_id=step))

    call.article_id, call.run_id = article.id, run_id
    return call


def rules(db_session):
    db_session.expire_all()
    return db_session.scalars(select(DetectionRule)).all()


def test_validate_sigma_reports_what_to_repair_and_accepts_a_good_rule(tools):
    assert tools("validate_sigma", {"sigma_yaml": "title: [unclosed"}).valid is False
    missing = tools("validate_sigma", {"sigma_yaml": "title: No detection\nlogsource:\n  category: process_creation\n"})
    assert missing.valid is False and missing.errors
    good = tools("validate_sigma", {"sigma_yaml": SIGMA})
    assert (good.valid, good.title, good.logsource.category) == (True, "Curl downloads to a public folder", "process_creation")
    with pytest.raises(ToolError, match="No Sigma was given"):
        tools("validate_sigma", {"sigma_yaml": None})


def test_convert_to_kql_gives_a_defender_query_or_says_why_not(tools):
    converted = tools("convert_to_kql", {"sigma_yaml": SIGMA})
    assert converted.error is None and converted.tables == ["DeviceProcessEvents"]
    unmappable = SIGMA.replace("category: process_creation\n  product: windows", "product: macos\n  service: unified_log")
    assert tools("convert_to_kql", {"sigma_yaml": unmappable}).kql is None


def test_a_gap_becomes_one_pending_rule_with_the_behaviours_attack_tags(tools, db_session):
    result = tools("draft_sigma_rule", {"article_id": tools.article_id, "behaviour": GAP,
                                        "draft": {"title": "Curl download", "sigma_yaml": SIGMA, "rationale": "why"}})

    assert (result.outcome, result.kql_status) == ("drafted", "ok")
    (rule,) = rules(db_session)
    assert (rule.id, rule.status, rule.run_id, rule.workflow_run_id) == (result.rule_id, "pending_review", None, tools.run_id)
    assert (rule.behaviour["index"], rule.behaviour["verdict"], rule.position) == (4, "not_covered", 4)
    assert "rules" not in rule.behaviour
    document = yaml.safe_load(rule.sigma_yaml)
    # The behaviour's techniques (T1562.001 is revoked: its successor), not the model's invented one; tactics kept.
    assert document["tags"] == ["attack.t1105", "attack.t1685", "attack.command_and_control"]
    assert (document["id"], document["status"], document["references"]) == (rule.id, "experimental", ["https://r.example.com/copper"])
    assert [(query.origin, query.status) for query in rule.queries] == [("converted", "ok")]
    assert rule.group_key == {"platform": "windows", "telemetry_category": "process_creation"}


def test_find_draft_says_which_gaps_still_need_a_rule_in_this_run_chain(tools, db_session):
    def find(behaviour, **kwargs):
        return tools("find_draft", {"article_id": tools.article_id, "behaviour": behaviour}, **kwargs)

    assert find({**GAP, "verdict": "covered"}).needed is False
    assert find(GAP).model_dump() == {"needed": True, "rule_id": None}
    drafted = tools("draft_sigma_rule", {"article_id": tools.article_id, "behaviour": GAP,
                                         "draft": {"title": "t", "sigma_yaml": SIGMA}})
    rerun = coverage_run(db_session, tools.article_id, rerun_of=tools.run_id)

    assert find(GAP, run=rerun).model_dump() == {"needed": False, "rule_id": drafted.rule_id}
    assert find({**GAP, "index": 5}, run=rerun).needed is True
    assert find(GAP, run=coverage_run(db_session, tools.article_id)).needed is True


def test_escapes_the_model_copied_from_its_input_are_undone_before_the_rule_is_checked_and_saved(tools, db_session):
    escaped = SIGMA.replace("'\\\\Users\\\\Public\\\\'", "'whoami &amp; net user &lt;x'")
    assert "&amp;" in escaped

    result = tools("draft_sigma_rule", {"article_id": tools.article_id, "behaviour": GAP,
                                        "draft": {"title": "t", "sigma_yaml": escaped}})

    assert result.outcome == "drafted"
    (rule,) = rules(db_session)
    assert "whoami & net user <x" in rule.sigma_yaml and "&amp;" not in rule.sigma_yaml
    assert "&amp;" not in (tools("convert_to_kql", {"sigma_yaml": escaped}).kql or "&amp;")


def test_a_gap_drafted_earlier_in_the_chain_keeps_its_rule_even_when_the_new_draft_is_invalid(tools, db_session):
    first = tools("draft_sigma_rule", {"article_id": tools.article_id, "behaviour": GAP,
                                       "draft": {"title": "Curl", "sigma_yaml": SIGMA}})
    rerun = coverage_run(db_session, tools.article_id, rerun_of=tools.run_id)

    again = tools("draft_sigma_rule", {"article_id": tools.article_id, "behaviour": GAP,
                                       "draft": {"title": "other", "sigma_yaml": "title: broken\n"}}, run=rerun)

    assert (again.outcome, again.rule_id, again.title) == ("already_drafted", first.rule_id, "Curl downloads to a public folder")


def test_drafting_again_in_the_same_run_chain_returns_the_first_rule(tools, db_session):
    given = {"article_id": tools.article_id, "behaviour": GAP, "draft": {"title": "t", "sigma_yaml": SIGMA}}
    first = tools("draft_sigma_rule", given)
    again = tools("draft_sigma_rule", given)
    rerun = coverage_run(db_session, tools.article_id, rerun_of=tools.run_id)
    from_rerun = tools("draft_sigma_rule", given, run=rerun)

    assert (again.outcome, again.rule_id) == ("already_drafted", first.rule_id)
    assert (from_rerun.outcome, from_rerun.rule_id) == ("already_drafted", first.rule_id)
    assert len(rules(db_session)) == 1


def test_a_new_coverage_run_drafts_again_and_the_second_is_flagged_as_a_duplicate(tools, db_session):
    given = {"article_id": tools.article_id, "behaviour": GAP, "draft": {"title": "t", "sigma_yaml": SIGMA}}
    first = tools("draft_sigma_rule", given)
    second = tools("draft_sigma_rule", given, run=coverage_run(db_session, tools.article_id))

    assert second.outcome == "drafted" and second.duplicate_of == first.rule_id


def test_covered_behaviours_are_never_drafted_and_invalid_drafts_are_not_saved(tools, db_session):
    with pytest.raises(ToolError, match="only for partially_covered and not_covered"):
        tools("draft_sigma_rule", {"article_id": tools.article_id, "behaviour": {**GAP, "verdict": "covered"},
                                   "draft": {"title": "t", "sigma_yaml": SIGMA}})
    invalid = tools("draft_sigma_rule", {"article_id": tools.article_id, "behaviour": GAP,
                                         "draft": {"title": "t", "sigma_yaml": "title: broken\n"}})
    assert invalid.outcome == "invalid" and invalid.errors and invalid.rule_id is None
    repaired = tools("draft_sigma_rule", {"article_id": tools.article_id, "behaviour": GAP,
                                          "draft": {"title": "t", "sigma_yaml": "title: broken\n"},
                                          "repaired": {"title": "fixed", "sigma_yaml": SIGMA}})
    assert repaired.outcome == "drafted"
    assert [rule.status for rule in rules(db_session)] == ["pending_review"]
