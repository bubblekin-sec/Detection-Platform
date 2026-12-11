"""Workflow definitions and runs through the HTTP API, executed by the real worker."""

from pathlib import Path

import pytest
from sqlalchemy import update

from app import worker
from app.models import Article, Source
from app.pipeline.workers import register
from workflow_engine.store import DefinitionVersion, Run

TWO_STEPS = {
    "name": "Article twice",
    "inputs": [{"name": "article_id", "type": "integer"}],
    "limits": {"token_budget": 1000},
    "steps": [
        {"id": "first", "type": "tool", "tool": "get_article", "input": {"article_id": "$input.article_id"}},
        {"id": "again", "type": "tool", "tool": "get_article", "input": {"article_id": "$steps.first.output.id"}},
    ],
}


@pytest.fixture
def article(db_session) -> Article:
    source = Source(slug="synthetic", name="Synthetic", url="https://s.example.com/", rss_url="https://s.example.com/feed",
                    active=False, check_frequency_seconds=3600, config={}, origin="user")
    db_session.add(source)
    db_session.flush()
    row = Article(source_id=source.id, url="https://s.example.com/a", title="Synthetic intrusion", content_text="cmd.exe /c whoami",
                  content_hash="0" * 64, word_count=3)
    db_session.add(row)
    db_session.commit()
    return row


def run_worker_once(monkeypatch, test_settings) -> None:
    monkeypatch.setenv("DATABASE_URL", test_settings.database_url)
    monkeypatch.setenv("LLM_PROVIDER", "offline")
    monkeypatch.chdir(Path(__file__).parent)  # no api/.env here
    assert worker.main(["--once"]) == 0


def test_a_saved_workflow_runs_through_the_worker_and_reports_each_step(db_client, article, monkeypatch, test_settings):
    saved = db_client.put("/api/workflows/article-twice", json=TWO_STEPS)
    assert saved.status_code == 201
    assert (saved.json()["version"], saved.json()["author"]) == (1, "local")

    queued = db_client.post("/api/workflows/article-twice/runs", json={"input": {"article_id": article.id}})
    assert queued.status_code == 202
    assert (queued.json()["status"], queued.json()["token_budget"]) == ("queued", 1000)

    run_worker_once(monkeypatch, test_settings)

    run = db_client.get(f"/api/workflow-runs/{queued.json()['id']}").json()
    assert (run["status"], run["workflow"], run["workflow_version"], run["error"]) == ("succeeded", "article-twice", 1, None)
    assert [(step["step_id"], step["status"], step["output"]["title"]) for step in run["steps"]] == [
        ("first", "succeeded", "Synthetic intrusion"), ("again", "succeeded", "Synthetic intrusion"),
    ]


def test_a_missing_article_fails_the_run_with_the_tools_message(db_client, db_session, monkeypatch, test_settings):
    db_client.put("/api/workflows/article-twice", json=TWO_STEPS)
    run_id = db_client.post("/api/workflows/article-twice/runs", json={"input": {"article_id": 999}}).json()["id"]

    run_worker_once(monkeypatch, test_settings)

    run = db_client.get(f"/api/workflow-runs/{run_id}").json()
    assert (run["status"], run["error"]) == ("failed", "Step 'first' failed: Article 999 not found.")


def test_a_steps_input_and_what_its_condition_compared_are_served_from_what_the_run_stored(
        db_client, db_session, article, monkeypatch, test_settings):
    first, again = TWO_STEPS["steps"]
    document = {**TWO_STEPS, "steps": [
        first, {**again, "when": {"value": "$steps.first.output.title", "in": ["Another article"]}}]}
    db_client.put("/api/workflows/article-twice", json=document)
    run_id = db_client.post("/api/workflows/article-twice/runs", json={"input": {"article_id": article.id}}).json()["id"]
    url = f"/api/workflow-runs/{run_id}/steps"
    queued = db_client.get(f"{url}/first/input")

    run_worker_once(monkeypatch, test_settings)

    assert db_client.get(f"{url}/first/input").json() == {
        "step_id": "first", "item_key": "", "type": "tool", "input": {"article_id": article.id}, "in_loop": False,
        "item": None, "when": None, "error": None}
    skipped = db_client.get(f"{url}/again/input").json()
    assert (skipped["input"], skipped["when"]) == (None, {
        "reference": "$steps.first.output.title", "compared": "Synthetic intrusion", "held": False})
    for response, message in [
        (queued, "'first' did not start in this run."),
        (db_client.get(f"{url}/nope/input"), "This run's workflow version has no step 'nope'."),
        (db_client.get(f"{url}/first/input", params={"item_key": "0"}),
         "'first' is not inside a for_each, so it has no item 0."),
        (db_client.get("/api/workflow-runs/999999/steps/first/input"), "Workflow run 999999 not found."),
    ]:
        assert (response.status_code, response.json()["detail"]["errors"]) == (404, [message])

    db_session.execute(update(DefinitionVersion).values(document={"name": "Article twice", "steps": "not a list"}))
    db_session.commit()
    unreadable = db_client.get(f"{url}/first/input")
    assert unreadable.status_code == 409 and "no longer reads as a workflow" in unreadable.json()["detail"]["errors"][0]


def test_an_invalid_document_is_rejected_per_field_and_nothing_is_saved(db_client, db_session):
    document = {**TWO_STEPS, "steps": [{"id": "first", "type": "tool", "tool": "get_article", "input": {"article_id": "$input.nope"}}]}

    response = db_client.put("/api/workflows/article-twice", json=document)

    assert response.status_code == 422
    assert response.json() == {"detail": {"errors": ["steps.0.input.article_id: no workflow input 'nope'"]}}
    assert db_client.get("/api/workflows").json() == []


def test_a_document_is_checked_exactly_as_saving_would_and_nothing_is_saved(db_client, db_session):
    document = {**TWO_STEPS, "steps": [{"id": "first", "type": "tool", "tool": "get_article", "input": {"article_id": "$input.nope"}}]}

    bad = db_client.post("/api/workflows/article-twice/validate", json=document)
    good = db_client.post("/api/workflows/article-twice/validate", json=TWO_STEPS)
    other = db_client.post("/api/workflows/article-twice/validate", json={**TWO_STEPS, "slug": "elsewhere"})

    assert (bad.status_code, bad.json()) == (422, {"detail": {"errors": ["steps.0.input.article_id: no workflow input 'nope'"]}})
    assert (good.status_code, good.json()) == (200, {"errors": []})
    assert other.json() == {"detail": {"errors": ["slug: must be 'article-twice', as in the URL"]}}
    assert db_client.get("/api/workflows").json() == []


def test_saving_again_versions_only_real_changes(db_client, db_session):
    assert db_client.put("/api/workflows/article-twice", json=TWO_STEPS).status_code == 201
    assert db_client.put("/api/workflows/article-twice", json=TWO_STEPS).status_code == 200
    assert db_client.put("/api/workflows/article-twice", json={**TWO_STEPS, "name": "Renamed"}).status_code == 201

    assert db_client.get("/api/workflows").json()[0] | {"updated_at": None} == {
        "slug": "article-twice", "name": "Renamed", "description": "", "latest_version": 2, "updated_at": None,
        "author": "local", "inputs": [{"name": "article_id", "type": "integer"}], "steps": 2, "loops": 0, "trigger": {"type": "manual"},
        "model_tier": None, "used_by": None, "allowed_tools": None, "max_turns": None, "max_step_tokens": None,
        "archived_at": None, "archived_by": None,
    }
    assert db_client.get("/api/workflows/article-twice").json()["document"]["name"] == "Renamed"


def test_every_version_stays_viewable_and_runnable(db_client, db_session, article, monkeypatch, test_settings):
    db_client.put("/api/workflows/article-twice", json=TWO_STEPS)
    db_client.put("/api/workflows/article-twice", json={**TWO_STEPS, "limits": {"token_budget": 2000}})

    versions = db_client.get("/api/workflows/article-twice/versions").json()
    assert [(v["version"], v["author"]) for v in versions] == [(2, "local"), (1, "local")]
    first = db_client.get("/api/workflows/article-twice/versions/1").json()
    assert (first["version"], first["document"]["limits"]["token_budget"]) == (1, 1000)
    missing = db_client.get("/api/workflows/article-twice/versions/9")
    assert (missing.status_code, missing.json()["detail"]["errors"]) == (
        404, ["Workflow 'article-twice' has no version 9; the latest is version 2."])
    assert db_client.get("/api/workflows/nope/versions").status_code == 404

    old = db_client.post("/api/workflows/article-twice/runs", json={"version": 1, "input": {"article_id": article.id}})
    latest = db_client.post("/api/workflows/article-twice/runs", json={"input": {"article_id": article.id}})
    assert (old.status_code, old.json()["workflow_version"], old.json()["token_budget"]) == (202, 1, 1000)
    assert (latest.json()["workflow_version"], latest.json()["token_budget"]) == (2, 2000)
    assert db_client.post("/api/workflows/article-twice/runs", json={"version": 9, "input": {}}).status_code == 404

    run_worker_once(monkeypatch, test_settings)
    assert db_client.get(f"/api/workflow-runs/{old.json()['id']}").json()["status"] == "succeeded"


def test_lowering_a_platform_maximum_caps_a_saved_version_instead_of_refusing_it(db_client, db_session, article):
    db_client.put("/api/workflows/article-twice", json={**TWO_STEPS, "limits": {"token_budget": 2000}})
    settings = db_client.app.state.settings
    db_client.app.state.settings = settings.model_copy(update={"workflow_max_token_budget": 1000, "workflow_max_steps": 1})

    queued = db_client.post("/api/workflows/article-twice/runs", json={"input": {"article_id": article.id}})

    assert (queued.status_code, queued.json()["token_budget"]) == (202, 1000)


def test_a_stored_document_that_no_longer_validates_is_listed_without_its_details(db_client, db_session):
    db_client.put("/api/workflows/article-twice", json=TWO_STEPS)
    db_session.execute(update(DefinitionVersion).values(document={"name": "Article twice", "steps": "not a list"}))
    db_session.commit()

    listed = db_client.get("/api/workflows")
    skills = db_client.get("/api/skills")

    assert listed.status_code == 200 and skills.status_code == 200
    assert (listed.json()[0]["name"], listed.json()[0]["steps"], listed.json()[0]["inputs"]) == ("Article twice", None, None)


def test_the_slug_in_the_document_must_match_the_url(db_client, db_session):
    response = db_client.put("/api/workflows/article-twice", json={**TWO_STEPS, "slug": "other"})

    assert response.status_code == 422
    assert response.json()["detail"]["errors"] == ["slug: must be 'article-twice', as in the URL"]


def test_a_definition_above_the_platform_maximum_is_rejected(db_client, db_session):
    response = db_client.put("/api/workflows/article-twice", json={**TWO_STEPS, "limits": {"token_budget": 10_000_000}})

    assert response.json()["detail"]["errors"] == ["limits.token_budget: at most 1000000 on this platform"]


def test_run_input_is_validated_and_unknown_workflows_are_404(db_client, db_session):
    db_client.put("/api/workflows/article-twice", json=TWO_STEPS)

    bad = db_client.post("/api/workflows/article-twice/runs", json={"input": {"article_id": "7"}})
    missing = db_client.post("/api/workflows/nope/runs", json={})

    assert (bad.status_code, bad.json()["detail"]["errors"]) == (422, ["input.article_id: Input should be a valid integer"])
    assert (missing.status_code, missing.json()["detail"]["errors"]) == (404, ["Workflow 'nope' not found."])


def test_a_queued_run_can_be_cancelled_once(db_client, db_session):
    db_client.put("/api/workflows/article-twice", json=TWO_STEPS)
    run_id = db_client.post("/api/workflows/article-twice/runs", json={"input": {"article_id": 1}}).json()["id"]

    cancelled = db_client.post(f"/api/workflow-runs/{run_id}/cancel")
    again = db_client.post(f"/api/workflow-runs/{run_id}/cancel")

    assert (cancelled.status_code, cancelled.json()["status"]) == (200, "cancelled")
    assert (again.status_code, again.json()["detail"]["errors"]) == (409, [f"Workflow run {run_id} already finished (cancelled)."])


def test_a_running_run_whose_worker_died_is_cancelled_at_once_and_a_live_workers_is_only_asked(db_client, db_session):
    db_client.put("/api/workflows/article-twice", json=TWO_STEPS)
    orphaned, busy = (db_client.post("/api/workflows/article-twice/runs", json={"input": {"article_id": 1}}).json()["id"]
                      for _ in range(2))
    register(db_session, "live-worker", "offline")  # a fresh heartbeat; "dead-worker" has none
    db_session.execute(update(Run).where(Run.id == orphaned).values(status="running", claimed_by="dead-worker"))
    db_session.execute(update(Run).where(Run.id == busy).values(status="running", claimed_by="live-worker"))
    db_session.commit()

    gone = db_client.post(f"/api/workflow-runs/{orphaned}/cancel").json()
    asked = db_client.post(f"/api/workflow-runs/{busy}/cancel").json()

    assert (gone["status"], gone["error"]) == ("cancelled", "Cancelled: the runner processing it had stopped.")
    assert (asked["status"], asked["cancel_requested"]) == ("running", True)


def test_the_published_schema_is_served(client):
    response = client.get("/api/workflow-schema")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/schema+json"
    assert response.json()["title"] == "WorkflowDefinition"


def test_the_tools_a_workflow_can_use_are_listed_with_their_schemas(client):
    response = client.get("/api/tools")

    assert response.status_code == 200
    tools = {tool["name"]: tool for tool in response.json()}
    article = tools["get_article"]
    assert article["description"]
    assert "article_id" in article["input_schema"]["properties"]
    assert article["output_schema"]["type"] == "object"
    assert tools["catalog_candidates"]["for_agents"] is True
    assert list(tools) == sorted(tools)


def test_a_failed_run_is_run_again_from_its_failed_step_and_a_succeeded_one_is_not(db_client, db_session, article,
                                                                                   monkeypatch, test_settings):
    document = {**TWO_STEPS, "steps": [TWO_STEPS["steps"][0],
                                       {"id": "missing", "type": "tool", "tool": "get_article", "input": {"article_id": "$input.other"}}],
                "inputs": [*TWO_STEPS["inputs"], {"name": "other", "type": "integer"}]}
    assert db_client.put("/api/workflows/article-twice", json=document).status_code == 201
    failed = db_client.post("/api/workflows/article-twice/runs", json={"input": {"article_id": article.id, "other": 999}}).json()
    run_worker_once(monkeypatch, test_settings)
    assert db_client.get(f"/api/workflow-runs/{failed['id']}").json()["status"] == "failed"

    rerun = db_client.post(f"/api/workflow-runs/{failed['id']}/rerun")
    assert rerun.status_code == 202
    assert (rerun.json()["rerun_of"], rerun.json()["status"], rerun.json()["input"]) == (
        failed["id"], "queued", {"article_id": article.id, "other": 999})
    run_worker_once(monkeypatch, test_settings)
    again = db_client.get(f"/api/workflow-runs/{rerun.json()['id']}").json()
    assert [(s["step_id"], s["status"], s["reused_from"]) for s in again["steps"]] == [
        ("first", "succeeded", failed["id"]), ("missing", "failed", None)]

    ok = db_client.post("/api/workflows/article-twice/runs", json={"input": {"article_id": article.id, "other": article.id}}).json()
    run_worker_once(monkeypatch, test_settings)
    refused = db_client.post(f"/api/workflow-runs/{ok['id']}/rerun")
    assert refused.status_code == 409
    assert refused.json()["detail"]["errors"] == [
        f"Run {ok['id']} is succeeded; only failed, cancelled or partially succeeded runs can be run again from their failed steps."]
    assert db_client.post("/api/workflow-runs/999999/rerun").status_code == 404


def test_a_workflows_runs_are_listed_newest_first_and_by_article(db_client, db_session, article):
    db_client.put("/api/workflows/article-twice", json=TWO_STEPS)
    first = db_client.post("/api/workflows/article-twice/runs", json={"input": {"article_id": article.id}}).json()["id"]
    other = db_client.post("/api/workflows/article-twice/runs", json={"input": {"article_id": 999}}).json()["id"]
    second = db_client.post("/api/workflows/article-twice/runs", json={"input": {"article_id": article.id}}).json()["id"]

    listed = db_client.get("/api/workflow-runs", params={"workflow": "article-twice"}).json()
    mine = db_client.get("/api/workflow-runs", params={"workflow": "article-twice", "article_id": article.id}).json()

    assert [run["id"] for run in listed] == [second, other, first]
    assert [run["id"] for run in mine] == [second, first]
    assert (mine[0]["status"], mine[0]["workflow_version"], mine[0]["input"]) == ("queued", 1, {"article_id": article.id})
    assert db_client.get("/api/workflow-runs", params={"workflow": "article-twice", "limit": 1}).json()[0]["id"] == second
    assert db_client.get("/api/workflow-runs", params={"workflow": "nothing"}).json() == []
    assert (mine[0]["workflow_name"], mine[0]["article_title"], listed[1]["article_title"]) == (
        TWO_STEPS["name"], article.title, None)  # 999 names no article

    # Without a workflow: every workflow's runs but the assistant's own, and a status filter.
    db_client.put("/api/workflows/assistant", json={**TWO_STEPS, "slug": "assistant", "name": "Assistant"})
    queued = db_client.post("/api/workflows/assistant/runs", json={"input": {"article_id": article.id}})
    assert queued.status_code == 202
    everything = db_client.get("/api/workflow-runs").json()
    assert [(run["id"], run["workflow"]) for run in everything] == [
        (second, "article-twice"), (other, "article-twice"), (first, "article-twice")]
    assert [run["id"] for run in db_client.get("/api/workflow-runs", params={"workflow": "assistant"}).json()] == [
        queued.json()["id"]]
    assert [run["id"] for run in db_client.get("/api/workflow-runs", params={"limit": 2}).json()] == [second, other]
    assert [run["id"] for run in db_client.get("/api/workflow-runs", params={"article_id": article.id}).json()] == [
        second, first]  # the assistant's run on the same article stays out
    assert db_client.get("/api/workflow-runs", params={"status": "succeeded"}).json() == []
    assert len(db_client.get("/api/workflow-runs", params={"status": "active"}).json()) == 3  # all queued
    assert db_client.get("/api/workflow-runs", params={"status": "attention"}).json() == []

    # Groups and single statuses: finished with errors is both finished and needs attention.
    db_session.execute(update(Run).where(Run.id == first).values(status="partially_succeeded"))
    db_session.execute(update(Run).where(Run.id == other).values(status="succeeded"))
    db_session.commit()

    def ids(status: str) -> list[int]:
        return [run["id"] for run in db_client.get("/api/workflow-runs", params={"status": status}).json()]

    assert (ids("finished"), ids("attention"), ids("active"), ids("succeeded"), ids("queued"), ids("nonsense")) == (
        [other, first], [first], [second], [other], [second], [])
    assert db_client.get(f"/api/workflow-runs/{first}").json()["article_title"] == article.title


def test_a_workflow_is_archived_out_of_the_library_and_restored(db_client):
    document = {"name": "Read", "inputs": [], "limits": {"token_budget": 100},
                "steps": [{"id": "read", "type": "tool", "tool": "article_stats", "input": {}}]}
    assert db_client.put("/api/workflows/read", json=document).status_code == 201

    archived = db_client.post("/api/workflows/read/archive").json()

    assert archived["archived_at"] and archived["archived_by"] == "local"
    assert db_client.get("/api/workflows").json() == []
    assert [entry["slug"] for entry in db_client.get("/api/workflows", params={"archived": True}).json()] == ["read"]
    assert db_client.get("/api/workflows/read").json()["archived_at"] == archived["archived_at"]
    run = db_client.post("/api/workflows/read/runs", json={})
    assert (run.status_code, run.json()["detail"]["errors"]) == (409, ["This workflow is archived. Restore it to run it."])
    for response in (db_client.put("/api/workflows/read", json=document),
                     db_client.post("/api/workflows/read/validate", json=document)):
        assert response.status_code == 422
        assert response.json()["detail"]["errors"][0].startswith("slug: an archived workflow has this slug")

    assert db_client.post("/api/workflows/read/restore").json()["archived_at"] is None
    assert db_client.post("/api/workflows/read/runs", json={}).status_code == 202
    assert db_client.post("/api/workflows/nobody/archive").status_code == 404
    assert db_client.post("/api/skills/nobody/restore").status_code == 404


def test_a_skill_in_use_and_the_assistant_cannot_be_archived(db_client):
    skill = {"name": "Sum up", "instructions": "Sum up.", "model_tier": "fast", "limits": {"max_output_tokens": 100},
             "input_schema": {"type": "object", "properties": {}},
             "output_schema": {"type": "object", "properties": {"text": {"type": "string"}}}}
    assert db_client.put("/api/skills/sum-up", json=skill).status_code == 201
    db_client.put("/api/workflows/uses-it", json={
        "name": "Uses it", "inputs": [], "limits": {"token_budget": 100},
        "steps": [{"id": "sum", "type": "skill", "skill": "sum-up", "input": {}}]})

    refused = db_client.post("/api/skills/sum-up/archive")

    assert (refused.status_code, refused.json()["detail"]["errors"]) == (
        409, ["Still used by uses-it. Change or archive that workflow first."])
    db_client.post("/api/workflows/uses-it/archive")
    assert db_client.post("/api/skills/sum-up/archive").status_code == 200
    assert db_client.get("/api/skills").json() == []
    assert db_client.post("/api/workflows/assistant/archive").status_code == 409
