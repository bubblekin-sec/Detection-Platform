"""Skills through the API, the seeded definitions, and the seeded workflow run by the real worker with a scripted model."""

from app import worker
from app.config import Settings
from app.workflows import LOCAL_IDENTITY, build_registry, caps
from app.workflows.seed import seed_definitions
from tests.fakes import ScriptedLLM
from tests.test_workflows_api import article, run_worker_once  # noqa: F401  (fixture)
from workflow_engine.attack import default_catalog
from workflow_engine.catalog import load_json_catalog

SKILL = {
    "name": "Summarise", "instructions": "Summarise the text.",
    "input_schema": {"type": "object", "required": ["text"], "properties": {"text": {"type": "string"}}},
    "output_schema": {"type": "object", "required": ["summary"], "properties": {"summary": {"type": "string"}}},
}


def seed(db_session, test_settings):
    registry = build_registry(lambda: db_session, test_settings)
    return seed_definitions(db_session, registry, caps(test_settings), LOCAL_IDENTITY)


def test_seeding_adds_the_built_in_skill_and_workflow_once(db_client, db_session, test_settings):
    first = seed(db_session, test_settings)
    db_client.put("/api/skills/extract-behaviours", json={
        **db_client.get("/api/skills/extract-behaviours").json()["document"], "instructions": "Edited by an engineer."})
    second = seed(db_session, test_settings)

    seeded = ["skill draft-sigma-rule", "skill extract-behaviours", "skill judge-coverage",
              "workflow article-behaviours", "workflow article-coverage"]
    assert first == {"added": seeded, "existing": [], "invalid": []}
    assert second == {"added": [], "existing": seeded, "invalid": []}
    assert db_client.get("/api/skills/extract-behaviours").json()["document"]["instructions"] == "Edited by an engineer."
    assert [s["slug"] for s in db_client.get("/api/skills").json()] == ["draft-sigma-rule", "extract-behaviours", "judge-coverage"]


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
