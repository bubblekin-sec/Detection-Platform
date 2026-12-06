"""The library assistant (slice 7): a message is a worker run of the seeded `assistant` workflow, which may read the
library and save drafts, never run or version anything."""

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import worker
from app.main import create_app
from tests.fakes import ScriptedLLM
from tests.test_workflow_skills_api import seed
from tests.test_workflows_api import run_worker_once
from workflow_engine.store import DefinitionVersion, Run

TITLE_WORKFLOW = {
    "slug": "article-title", "name": "Article title", "description": "Reads an article.",
    "inputs": [{"name": "article_id", "type": "integer"}],
    "steps": [{"id": "article", "type": "tool", "tool": "get_article", "input": {"article_id": "$input.article_id"}}],
}


def count(session, model) -> int:
    return session.scalar(select(func.count()).select_from(model))


def test_a_message_runs_on_the_worker_and_leaves_a_draft_to_open_in_the_editor(db_client, db_session, monkeypatch,
                                                                                test_settings):
    seed(db_session, test_settings)
    versions = count(db_session, DefinitionVersion)
    llm = ScriptedLLM()
    llm.queue_tool_turns(
        [("get_definition_schema", {"kind": "workflow"})],
        [("save_draft", {"kind": "workflow", "document": {**TITLE_WORKFLOW, "steps": []}})],  # invalid: refused
        [("save_draft", {"kind": "workflow", "document": TITLE_WORKFLOW, "note": "Reads one article."})],
        {"reply": "Drafted article-title. Open it in the library and save it to use it.", "needs_answer": False},
    )
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: llm)

    sent = db_client.post("/api/assistant/messages", json={
        "message": "A workflow that reads an article", "conversation": [{"role": "user", "text": "hello"}]})
    assert sent.status_code == 202
    run_id = sent.json()["id"]
    assert (sent.json()["workflow"], sent.json()["status"]) == ("assistant", "queued")
    run_worker_once(monkeypatch, test_settings)

    run = db_client.get(f"/api/workflow-runs/{run_id}").json()
    (step,) = run["steps"]
    assert (run["status"], step["output"]) == ("succeeded", {
        "reply": "Drafted article-title. Open it in the library and save it to use it.", "needs_answer": False})
    assert [call["status"] for call in step["trace"]["calls"]] == ["ok", "error", "ok"]
    assert "Not saved; fix these" in step["trace"]["calls"][1]["error"]
    (draft,) = db_client.get(f"/api/drafts?run_id={run_id}").json()
    assert (draft["slug"], draft["kind"], draft["note"], draft["run_id"], draft["base_version"],
            draft["latest_version"]) == ("article-title", "workflow", "Reads one article.", run_id, None, None)
    assert db_client.get(f"/api/drafts/{draft['id']}").json()["document"]["steps"] == TITLE_WORKFLOW["steps"]
    # A draft is not a version: nothing new in the library, and it saves only through the editor's PUT.
    assert count(db_session, DefinitionVersion) == versions
    assert db_client.get("/api/workflows/article-title").status_code == 404
    assert db_client.put("/api/workflows/article-title", json=draft["document"]).status_code == 201
    assert "You cannot run workflows" in llm.calls[0]["system"]


def test_a_reply_that_asks_a_question_is_stored_as_one_and_the_answer_is_sent_with_it(db_client, db_session,
                                                                                      monkeypatch, test_settings):
    seed(db_session, test_settings)
    question = {"reply": "Enrich from which source: the catalog or the article itself?", "needs_answer": True}
    llm = ScriptedLLM()
    llm.queue_tool_turns(question, {"reply": "Drafted enrich-iocs.", "needs_answer": False})
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: llm)

    asked = db_client.post("/api/assistant/messages", json={"message": "A workflow that enriches IOCs"}).json()["id"]
    run_worker_once(monkeypatch, test_settings)

    run = db_client.get(f"/api/workflow-runs/{asked}").json()
    assert (run["status"], run["steps"][0]["output"]) == ("succeeded", question)
    assert db_client.get(f"/api/drafts?run_id={asked}").json() == []
    system = llm.calls[0]["system"]
    assert "needs_answer" in system and "sensible small draft" not in system

    # The answer is a new run; the browser sends the question with it, which is all the "waiting" there is.
    answered = db_client.post("/api/assistant/messages", json={"message": "The catalog", "conversation": [
        {"role": "user", "text": "A workflow that enriches IOCs"}, {"role": "assistant", "text": question["reply"]}]})
    run_worker_once(monkeypatch, test_settings)

    assert "Enrich from which source" in llm.calls[-1]["user"] and "The catalog" in llm.calls[-1]["user"]
    assert db_client.get(f"/api/workflow-runs/{answered.json()['id']}").json()["steps"][0]["output"] == {
        "reply": "Drafted enrich-iocs.", "needs_answer": False}


def test_a_missing_tool_is_filed_as_a_request_that_registers_nothing(db_client, db_session, monkeypatch, test_settings):
    seed(db_session, test_settings)
    request = {
        "name": "domain_reputation", "purpose": "Looks one domain up in the reputation service.",
        "input_schema": {"type": "object", "required": ["domain"], "properties": {"domain": {"type": "string"}}},
        "output_schema": {"type": "object", "required": ["verdict"], "properties": {"verdict": {"type": "string"}}},
        "example": {"input": {"domain": "example.test"}, "output": {"verdict": "clean"}},
        "considered": [{"tool": "get_article", "why_not": "Reads an article; looks nothing up."}],
        "reaches": "The reputation service's API, with a key.", "writes": False, "note": "For a domain-check workflow.",
    }
    llm = ScriptedLLM()
    llm.queue_tool_turns(
        [("request_tool", {**request, "name": "get_article"})],  # registered: refused
        [("request_tool", request)],
        {"reply": "Filed a request for domain_reputation; a developer has to build it.", "needs_answer": False},
    )
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: llm)
    tools_before = [tool["name"] for tool in db_client.get("/api/tools").json()]
    versions = count(db_session, DefinitionVersion)

    run_id = db_client.post("/api/assistant/messages", json={"message": "Check an article's domains"}).json()["id"]
    run_worker_once(monkeypatch, test_settings)

    (step,) = db_client.get(f"/api/workflow-runs/{run_id}").json()["steps"]
    assert [call["status"] for call in step["trace"]["calls"]] == ["error", "ok"]
    assert "already registered" in step["trace"]["calls"][0]["error"]
    (draft,) = db_client.get(f"/api/drafts?run_id={run_id}").json()
    assert (draft["kind"], draft["slug"], draft["name"], draft["note"], draft["base_version"], draft["latest_version"]) == (
        "tool_request", "domain_reputation", "domain_reputation", "For a domain-check workflow.", None, None)
    assert db_client.get(f"/api/drafts/{draft['id']}").json()["document"]["reaches"] == request["reaches"]
    # Nothing was registered, versioned or made usable: the name is still unknown to a workflow.
    assert [tool["name"] for tool in db_client.get("/api/tools").json()] == tools_before
    assert count(db_session, DefinitionVersion) == versions
    uses_it = {**TITLE_WORKFLOW, "steps": [{"id": "look", "type": "tool", "tool": "domain_reputation", "input": {}}]}
    refused = db_client.put("/api/workflows/article-title", json=uses_it)
    assert (refused.status_code, refused.json()["detail"]["errors"]) == (422, ["steps.0.tool: unknown tool 'domain_reputation'"])
    # A request is not a definition: neither library route saves it, under any slug.
    for route in ("/api/skills/domain-reputation", "/api/workflows/domain-reputation"):
        assert db_client.put(route, json={**draft["document"], "slug": "domain-reputation"}).status_code == 422
    assert count(db_session, DefinitionVersion) == versions


def test_the_assistant_cannot_reach_tools_outside_its_list(db_client, db_session, monkeypatch, test_settings):
    seed(db_session, test_settings)
    llm = ScriptedLLM()
    llm.queue_tool_turns([("draft_sigma_rule", {"behaviour": {}})], {"reply": "I can't do that.", "needs_answer": False})
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: llm)
    run_id = db_client.post("/api/assistant/messages", json={"message": "write a rule"}).json()["id"]
    run_worker_once(monkeypatch, test_settings)

    (step,) = db_client.get(f"/api/workflow-runs/{run_id}").json()["steps"]
    assert step["trace"]["calls"][0]["status"] == "refused"
    assert set(llm.calls[0]["tools"]) == {"list_tools", "list_definitions", "get_definition", "get_definition_schema",
                                          "validate_definition", "save_draft", "request_tool", "list_datasets",
                                          "draft_data_query"}
    assert count(db_session, Run) == 1


def test_messages_are_capped_per_day_and_a_cap_of_zero_turns_the_assistant_off(db_session, test_settings):
    seed(db_session, test_settings)
    with TestClient(create_app(test_settings.model_copy(update={"assistant_max_messages_per_day": 1}))) as client:
        assert client.post("/api/assistant/messages", json={"message": "one"}).status_code == 202
        over = client.post("/api/assistant/messages", json={"message": "two"})
    assert (over.status_code, over.json()["detail"]["errors"]) == (429, [
        "The assistant's 1 messages for today are used up; it takes messages again after midnight UTC."])
    with TestClient(create_app(test_settings.model_copy(update={"assistant_max_messages_per_day": 0}))) as client:
        off = client.post("/api/assistant/messages", json={"message": "one"})
    assert (off.status_code, "turned off" in off.json()["detail"]["errors"][0]) == (429, True)
    assert count(db_session, Run) == 1


def test_a_message_is_bounded_and_needs_the_seeded_workflow(db_client, db_session, test_settings):
    assert db_client.post("/api/assistant/messages", json={"message": "x"}).status_code == 409
    seed(db_session, test_settings)
    too_long = db_client.post("/api/assistant/messages", json={"message": "x" * 4001})
    assert too_long.status_code == 422
    history = [{"role": "user", "text": "x"}] * 11
    assert db_client.post("/api/assistant/messages", json={"message": "x", "conversation": history}).status_code == 422
    assert db_client.get("/api/drafts/999").status_code == 404
    names = [spec["name"] for spec in db_client.get("/api/assistant/tools").json()]
    assert names == ["list_tools", "list_definitions", "get_definition", "get_definition_schema", "validate_definition",
                     "save_draft", "request_tool"]


def test_a_message_is_refused_when_the_assistant_skill_no_longer_fits(db_client, db_session, test_settings):
    seed(db_session, test_settings)
    skill = db_client.get("/api/skills/assistant").json()["document"]
    schema = skill["input_schema"]
    changed = {**skill, "input_schema": {**schema, "required": [*schema["required"], "topic"],
                                         "properties": {**schema["properties"], "topic": {"type": "string"}}}}
    assert db_client.put("/api/skills/assistant", json=changed).status_code == 201

    refused = db_client.post("/api/assistant/messages", json={"message": "x"})

    assert refused.status_code == 409
    assert "no longer fits" in refused.json()["detail"]["errors"][0]
    assert count(db_session, Run) == 0


def test_the_cap_counts_runs_started_from_the_library_and_reruns(db_session, monkeypatch, test_settings):
    seed(db_session, test_settings)
    settings = test_settings.model_copy(update={"assistant_max_messages_per_day": 1})
    with TestClient(create_app(settings)) as client:
        run_id = client.post("/api/workflows/assistant/runs", json={"input": {"message": "x", "conversation": []}}).json()["id"]
        assert client.post("/api/assistant/messages", json={"message": "two"}).status_code == 429
        client.post(f"/api/workflow-runs/{run_id}/cancel")
        assert client.post(f"/api/workflow-runs/{run_id}/rerun").status_code == 429
    assert count(db_session, Run) == 1


QUERY = {
    "name": "articles_by_source", "description": "Articles fetched in the last day, by source.", "dataset": "articles",
    "where": [{"field": "fetched_at", "op": "within_hours", "value": 24}],
    "group_by": ["source"], "aggregates": [{"name": "articles", "fn": "count"}],
}


def test_a_data_query_is_drafted_for_the_query_editor_and_is_no_tool_until_saved(db_client, db_session, monkeypatch,
                                                                                 test_settings):
    seed(db_session, test_settings)
    llm = ScriptedLLM()
    llm.queue_tool_turns(
        [("list_datasets", {})],
        [("draft_data_query", {"document": {**QUERY, "select": ["content_text"]}})],  # invalid: refused
        [("draft_data_query", {"document": QUERY, "note": "Counts the last day's articles per source."})],
        {"reply": "Drafted articles_by_source. Save it in the library to make it a tool.", "needs_answer": False},
    )
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: llm)

    run_id = db_client.post("/api/assistant/messages", json={"message": "How many articles per source today?"}).json()["id"]
    run_worker_once(monkeypatch, test_settings)

    (step,) = db_client.get(f"/api/workflow-runs/{run_id}").json()["steps"]
    assert [call["status"] for call in step["trace"]["calls"]] == ["ok", "error", "ok"]
    assert "no field 'content_text'" in step["trace"]["calls"][1]["error"]
    (draft,) = db_client.get(f"/api/drafts?run_id={run_id}").json()
    assert (draft["kind"], draft["slug"], draft["note"], draft["base_version"], draft["latest_version"]) == (
        "data_query", "articles_by_source", "Counts the last day's articles per source.", None, None)
    assert draft["document"]["aggregates"] == [{"name": "articles", "fn": "count", "field": None}]  # stored parsed, as saved
    assert "articles_by_source" not in {tool["name"] for tool in db_client.get("/api/tools").json()}

    assert db_client.put("/api/data-queries/articles_by_source", json=draft["document"]).status_code == 201
    assert db_client.get(f"/api/drafts/{draft['id']}").json()["latest_version"] == 1


def test_the_datasets_the_assistant_reads_hold_no_article_text_and_show_saved_queries(db_client, db_session):
    from app.workflows.query_drafts import list_datasets

    assert db_client.put("/api/data-queries/articles_by_source", json=QUERY).status_code == 201
    listed = list_datasets(db_session)
    fields = {(dataset.name, field.name) for dataset in listed.datasets for field in dataset.fields}
    assert ("articles", "title") in fields and not any(name in {"content_text", "sigma_yaml"} for _, name in fields)
    assert "within_hours" in listed.filter_ops and "count_true" in listed.aggregates
    (saved,) = listed.saved_queries
    assert (saved.name, saved.version, saved.document["dataset"]) == ("articles_by_source", 1, "articles")


def test_a_query_draft_is_checked_as_saving_would_and_an_edit_records_what_it_replaces(db_client, db_session,
                                                                                      monkeypatch, test_settings):
    seed(db_session, test_settings)
    assert db_client.put("/api/data-queries/articles_by_source", json=QUERY).status_code == 201
    pending = {"name": "pending_rules", "description": "Rules awaiting review.", "dataset": "detection_rules",
               "where": [{"field": "status", "op": "eq", "value": "pending_review"}],
               "aggregates": [{"name": "rules", "fn": "count"}]}  # one row of totals: no group_by needed
    llm = ScriptedLLM()
    llm.queue_tool_turns(
        [("draft_data_query", {"document": {**pending, "name": "get_article"}})],  # a built-in tool's name
        [("draft_data_query", {"document": pending})],
        [("draft_data_query", {"document": {**QUERY, "where": [{"field": "fetched_at", "op": "within_hours", "value": 48}]}})],
        {"reply": "Drafted two queries.", "needs_answer": False},
    )
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: llm)

    run_id = db_client.post("/api/assistant/messages", json={"message": "Pending rules; and the last two days"}).json()["id"]
    run_worker_once(monkeypatch, test_settings)

    (step,) = db_client.get(f"/api/workflow-runs/{run_id}").json()["steps"]
    calls = step["trace"]["calls"]
    assert [call["status"] for call in calls] == ["error", "ok", "ok"]
    assert "is the name of a tool built into the platform" in calls[0]["error"]
    assert "replaces version 1 of the saved query 'articles_by_source'" in calls[2]["output"]["note"]
    new, edit = db_client.get(f"/api/drafts?run_id={run_id}").json()
    assert (new["slug"], new["base_version"], new["latest_version"]) == ("pending_rules", None, None)
    assert (edit["slug"], edit["base_version"], edit["latest_version"]) == ("articles_by_source", 1, 1)
