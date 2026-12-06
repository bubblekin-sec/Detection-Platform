"""Skills through the API, the seeded definitions, and the seeded workflow run by the real worker with a scripted model."""

from sqlalchemy.orm import sessionmaker

from app import worker
from app.config import Settings
from app.workflows import LOCAL_IDENTITY, build_registry, caps
from app.workflows.seed import seed_definitions
from tests.fakes import ScriptedLLM
from tests.test_workflows_api import article, run_worker_once  # noqa: F401  (fixture)
from workflow_engine.attack import default_catalog
from workflow_engine.catalog import load_json_catalog
from workflow_engine.store import Run

SKILL = {
    "name": "Summarise", "instructions": "Summarise the text.",
    "input_schema": {"type": "object", "required": ["text"], "properties": {"text": {"type": "string"}}},
    "output_schema": {"type": "object", "required": ["summary"], "properties": {"summary": {"type": "string"}}},
}


def seed(db_session, test_settings):
    # a session factory of its own, as the API and worker have: the registry's lookups open and close sessions
    registry = build_registry(sessionmaker(db_session.get_bind()), test_settings)
    return seed_definitions(db_session, registry, caps(test_settings), LOCAL_IDENTITY)


def test_seeding_adds_the_built_in_skill_and_workflow_once(db_client, db_session, test_settings):
    first = seed(db_session, test_settings)
    db_client.put("/api/skills/extract-behaviours", json={
        **db_client.get("/api/skills/extract-behaviours").json()["document"], "instructions": "Edited by an engineer."})
    second = seed(db_session, test_settings)

    seeded = ["skill assistant", "skill draft-sigma-rule", "skill extract-behaviours", "skill judge-coverage-agent",
              "skill judge-coverage", "workflow article-behaviours", "workflow article-coverage", "workflow assistant"]
    assert first == {"added": seeded, "existing": [], "invalid": []}
    assert second == {"added": [], "existing": seeded, "invalid": []}
    assert db_client.get("/api/skills/extract-behaviours").json()["document"]["instructions"] == "Edited by an engineer."
    assert [s["slug"] for s in db_client.get("/api/skills").json()] == ["assistant", "draft-sigma-rule", "extract-behaviours", "judge-coverage",
                                                                         "judge-coverage-agent"]


def test_a_skill_is_saved_and_versioned_and_an_invalid_one_rejected_per_field(db_client, db_session):
    saved = db_client.put("/api/skills/summarise", json=SKILL)
    unchanged = db_client.put("/api/skills/summarise", json=SKILL)
    invalid = db_client.put("/api/skills/summarise", json={**SKILL, "model_tier": "huge",
                                                         "output_schema": {"type": "object", "properties": {"x": {"type": "date"}}}})

    assert (saved.status_code, saved.json()["version"], unchanged.status_code) == (201, 1, 200)
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["errors"] == ["model_tier: Input should be 'fast' or 'strong'"]
    invalid = db_client.put("/api/skills/summarise", json={**SKILL, "output_schema": {"type": "object", "properties": {"x": {"type": "date"}}}})
    assert invalid.json()["detail"]["errors"] == [
        "output_schema.properties.x.type: must be one of object, array, string, integer, number, boolean"]


def test_skills_list_their_tier_and_users_and_keep_every_version(db_client, db_session):
    db_client.put("/api/skills/summarise", json=SKILL)
    db_client.put("/api/skills/summarise", json={**SKILL, "instructions": "Summarise briefly."})
    db_client.put("/api/workflows/brief", json={"name": "Brief", "inputs": [{"name": "t", "type": "string"}],
                                                "steps": [{"id": "s", "type": "skill", "skill": "summarise",
                                                           "input": {"text": "$input.t"}}]})

    (summary,) = db_client.get("/api/skills").json()
    assert (summary["model_tier"], summary["used_by"], summary["latest_version"]) == ("strong", ["brief"], 2)
    assert [v["version"] for v in db_client.get("/api/skills/summarise/versions").json()] == [2, 1]
    assert db_client.get("/api/skills/summarise/versions/1").json()["document"]["instructions"] == "Summarise the text."


def test_a_version_that_no_longer_fits_its_skills_is_refused_before_anything_is_queued(db_client, db_session):
    db_client.put("/api/skills/summarise", json=SKILL)
    db_client.put("/api/workflows/brief", json={"name": "Brief", "inputs": [{"name": "t", "type": "string"}],
                                                "steps": [{"id": "s", "type": "skill", "skill": "summarise",
                                                           "input": {"text": "$input.t"}}]})
    needs_more = {**SKILL, "input_schema": {"type": "object", "required": ["text", "style"], "properties": {
        "text": {"type": "string"}, "style": {"type": "string"}}}}
    db_client.put("/api/skills/summarise", json=needs_more)

    refused = db_client.post("/api/workflows/brief/runs", json={"input": {"t": "x"}})

    assert refused.status_code == 409
    errors = refused.json()["detail"]["errors"]
    assert errors[0].startswith("Version 1 of 'brief' no longer fits the current skills or tools")
    assert any(error.startswith("steps.0.input") and "style" in error for error in errors[1:]), errors
    assert db_session.query(Run).count() == 0
    db_client.put("/api/skills/summarise", json=SKILL)  # compatible again
    assert db_client.post("/api/workflows/brief/runs", json={"input": {"t": "x"}}).status_code == 202


def test_a_workflow_must_name_a_saved_skill_and_wire_it_correctly(db_client, db_session):
    db_client.put("/api/skills/summarise", json=SKILL)
    workflow = {"name": "W", "inputs": [{"name": "n", "type": "integer"}], "steps": [
        {"id": "a", "type": "skill", "skill": "summarise", "input": {"text": "$input.n"}},
        {"id": "b", "type": "skill", "skill": "missing"},
    ]}

    response = db_client.put("/api/workflows/w", json=workflow)

    assert response.json()["detail"]["errors"] == [
        "steps.0.input.text: expected string, got integer", "steps.1.skill: no saved skill 'missing'"]


def test_the_seeded_workflow_extracts_verifies_and_checks_behaviours(db_client, db_session, article, monkeypatch, test_settings):
    seed(db_session, test_settings)
    llm = ScriptedLLM()
    llm.queue("ExtractBehavioursOutput", {"behaviours": [
        {"summary": "cmd runs whoami", "quote": "cmd.exe /c whoami", "techniques": ["T1033"], "platform": "windows"},
        {"summary": "made up", "quote": "net group /domain", "techniques": ["T1087.002"], "platform": "windows"},
        {"summary": "renamed technique", "quote": "whoami", "techniques": ["T1086"], "platform": "windows"},
    ]})
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: llm)
    run_id = db_client.post("/api/workflows/article-behaviours/runs", json={"input": {"article_id": article.id}}).json()["id"]

    run_worker_once(monkeypatch, test_settings)

    run = db_client.get(f"/api/workflow-runs/{run_id}").json()
    steps = {step["step_id"]: step for step in run["steps"]}
    assert (run["status"], run["skill_versions"], run["tokens_used"]) == ("succeeded", {"extract-behaviours": 1}, 1350)
    assert (steps["extract"]["model"], llm.calls[0]["model"], llm.calls[0]["fallbacks"]) == ("claude-opus-5-5",) * 2 + (True,)
    assert steps["quotes"]["output"]["unverified_count"] == 1
    assert [(item["summary"], item["techniques"]) for item in steps["techniques"]["output"]["items"]] == [
        ("cmd runs whoami", ["T1033"]), ("renamed technique", ["T1059.001"])]


def test_the_skill_schema_is_published(client):
    response = client.get("/api/skill-schema")

    assert response.json()["title"] == "SkillDefinition"


def test_the_synthetic_catalog_loads_and_its_old_technique_ids_still_resolve():
    catalog = load_json_catalog(Settings().workflow_catalog_path, attack=default_catalog())

    assert len(catalog.entries) == 40
    assert {entry.query_language for entry in catalog.entries} == {"kql", "xql"}
    # T1685 is the current id of T1562.001 (tagged on DET-0019); T1070.001 (DET-0018) is now its sub-technique T1685.005.
    hits = catalog.by_technique(["T1685"])
    assert [(hit.entry.id, hit.relation, hit.matched) for hit in hits] == [
        ("DET-0018", "sub_technique", "T1070.001"), ("DET-0019", "exact", "T1562.001")]


AGENT = {**SKILL, "name": "Title finder", "instructions": "Look the article up, then answer.",
         "input_schema": {"type": "object", "required": ["article_id"], "properties": {"article_id": {"type": "integer"}}},
         "allowed_tools": ["get_article"], "limits": {"max_output_tokens": 500, "max_turns": 3, "max_step_tokens": 9000}}


def test_an_agent_skill_may_call_only_tools_marked_for_agents(db_client, db_session):
    refused = db_client.put("/api/skills/title-finder", json={**AGENT, "allowed_tools": ["draft_sigma_rule"]})

    assert refused.status_code == 422
    (error,) = refused.json()["detail"]["errors"]
    assert error.startswith("allowed_tools.0: 'draft_sigma_rule' is not a tool agents may call; available: ")
    assert "get_article" in error and "catalog_candidates" in error
    assert db_client.put("/api/skills/title-finder", json=AGENT).status_code == 201
    (summary,) = db_client.get("/api/skills").json()
    assert (summary["allowed_tools"], summary["max_turns"], summary["max_step_tokens"]) == (["get_article"], 3, 9000)


def test_an_agent_step_runs_through_the_worker_and_its_trace_is_shown(db_client, db_session, article, monkeypatch,
                                                                      test_settings):
    db_client.put("/api/skills/title-finder", json=AGENT)
    db_client.put("/api/workflows/titles", json={"name": "Titles", "inputs": [{"name": "article_id", "type": "integer"}],
                                                 "steps": [{"id": "find", "type": "agent", "skill": "title-finder",
                                                            "input": {"article_id": "$input.article_id"}}]})
    llm = ScriptedLLM()
    llm.queue_tool_turns([("get_article", {"article_id": article.id})], {"summary": "A title"})
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: llm)
    run_id = db_client.post("/api/workflows/titles/runs", json={"input": {"article_id": article.id}}).json()["id"]

    run_worker_once(monkeypatch, test_settings)

    shown = db_client.get(f"/api/workflow-runs/{run_id}").json()
    (step,) = shown["steps"]
    assert (shown["status"], step["output"], step["model"]) == ("succeeded", {"summary": "A title"},
                                                                test_settings.workflow_strong_model)
    assert (step["trace"]["turns"], step["trace"]["stop"]) == (2, "answered")
    assert [(c["tool"], c["status"]) for c in step["trace"]["calls"]] == [("get_article", "ok")]
    assert [(c["tools"], c["final"], c["history"]) for c in llm.calls] == [(["get_article"], False, 0),
                                                                           (["get_article"], False, 2)]
