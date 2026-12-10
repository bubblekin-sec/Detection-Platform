"""The library assistant (slice 7): a message is a worker run of the seeded `assistant` workflow, which may read the
library and save drafts, never run or version anything."""

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import worker
from app.main import create_app
from tests.fakes import ScriptedLLM
from tests.test_workflow_skills_api import seed
from tests.test_workflows_api import run_worker_once
from workflow_engine import ToolError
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
                                          "validate_definition", "save_draft", "propose_run", "request_tool", "list_datasets",
                                          "draft_data_query", "list_hunting_catalog", "draft_hunting_query"}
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
                     "save_draft", "propose_run", "request_tool"]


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


# Hunting queries (assistant authoring increment 7.9.1)

HUNT = {
    "name": "process_by_host", "description": "Process starts on one device.", "platform": "defender",
    "query": "DeviceProcessEvents\n| where DeviceName =~ host\n| project Timestamp, FileName, ProcessCommandLine",
    "lookback_hours": 24,
    "input_schema": {"type": "object", "required": ["host"], "properties": {"host": {"type": "string", "maxLength": 100}}},
}


def test_a_hunting_query_is_drafted_for_its_editor_an_unknown_column_refused_and_is_no_tool_until_saved(
        db_client, db_session, monkeypatch, test_settings):
    seed(db_session, test_settings)
    llm = ScriptedLLM()
    llm.queue_tool_turns(
        [("list_hunting_catalog", {"platform": "defender"})],
        [("list_hunting_catalog", {"platform": "defender", "tables": ["DeviceProcessEvents"]})],
        [("draft_hunting_query", {"document": {**HUNT, "query": HUNT["query"] + ", Statuz"}})],  # an invented column
        [("draft_hunting_query", {"document": HUNT, "note": "Process starts on the host an alert names."})],
        {"reply": "Drafted process_by_host. Nothing runs until you save it.", "needs_answer": False},
    )
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: llm)

    run_id = db_client.post("/api/assistant/messages", json={"message": "What ran on a host?"}).json()["id"]
    run_worker_once(monkeypatch, test_settings)

    (step,) = db_client.get(f"/api/workflow-runs/{run_id}").json()["steps"]
    calls = step["trace"]["calls"]
    assert [call["status"] for call in calls] == ["ok", "ok", "error", "ok"]
    listed = {table["name"]: table for table in calls[1]["output"]["tables"]}
    assert "ProcessCommandLine" in listed["DeviceProcessEvents"]["columns"] and listed["AlertInfo"]["columns"] is None
    assert "Statuz is not a column of DeviceProcessEvents" in calls[2]["error"]
    assert "Nothing is sent to the tenant" in calls[3]["output"]["note"]
    (draft,) = db_client.get(f"/api/drafts?run_id={run_id}").json()
    assert (draft["kind"], draft["slug"], draft["note"], draft["base_version"], draft["latest_version"]) == (
        "hunting_query", "process_by_host", "Process starts on the host an alert names.", None, None)
    assert draft["document"]["input_schema"] == HUNT["input_schema"]
    assert "process_by_host" not in {tool["name"] for tool in db_client.get("/api/tools").json()}

    assert db_client.put("/api/hunting-queries/process_by_host", json=draft["document"]).status_code == 201
    assert db_client.get(f"/api/drafts/{draft['id']}").json()["latest_version"] == 1


def test_the_hunting_catalog_lists_tables_columns_on_request_rules_and_saved_queries(db_client, db_session,
                                                                                     test_settings):
    from app.workflows.hunting_drafts import ListHuntingCatalogInput, list_hunting_catalog

    assert db_client.put("/api/hunting-queries/process_by_host", json=HUNT).status_code == 201
    defender = list_hunting_catalog(db_session, test_settings, ListHuntingCatalogInput())
    tables = {table.name: table for table in defender.tables}
    assert all(table.columns is None for table in defender.tables) and tables["DeviceProcessEvents"].column_count > 10
    assert tables["DeviceProcessEvents"].collected is ("DeviceProcessEvents" in test_settings.telemetry_inventory)
    assert any("externaldata" in rule for rule in defender.rules) and "maxLength" in defender.inputs
    assert [(query.name, query.platform) for query in defender.saved_queries] == [("process_by_host", "defender")]
    assert defender.saved_documents == [] and not defender.saved_queries_truncated
    assert f"at most {test_settings.hunting_max_lookback_hours:,} hours" in defender.document_format

    xsiam = list_hunting_catalog(db_session, test_settings, ListHuntingCatalogInput(platform="xsiam", tables=["xdr_data"]))
    (dataset,) = xsiam.tables
    assert (dataset.name, dataset.collected, "agent_hostname" in dataset.columns) == ("xdr_data", None, True)
    assert any("target, call, config and datamodel are refused" in rule for rule in xsiam.rules)
    assert xsiam.saved_queries == []  # a call for columns stays small
    every = list_hunting_catalog(db_session, test_settings, ListHuntingCatalogInput(platform="xsiam"))
    assert [(query.name, query.platform) for query in every.saved_queries] == [("process_by_host", "defender")]
    from app.hunting.saved import platform_row_cap
    assert f"at most {platform_row_cap('xsiam', test_settings):,} are returned" in every.document_format

    named = list_hunting_catalog(db_session, test_settings, ListHuntingCatalogInput(saved=["process_by_host"]))
    (document,) = named.saved_documents
    assert (document.version, document.document["query"], named.saved_queries) == (1, HUNT["query"], [])
    with pytest.raises(ToolError, match="No saved hunting query is named nope"):
        list_hunting_catalog(db_session, test_settings, ListHuntingCatalogInput(saved=["nope"]))


def test_the_hunting_catalog_stays_within_the_engines_result_cap_with_a_large_library(db_client, db_session,
                                                                                       monkeypatch, test_settings):
    long_query = HUNT["query"] + "\n" + "\n".join(f"// note {n} " + "x" * 60 for n in range(100))
    for n in range(8):
        document = {**HUNT, "name": f"process_by_host_{n}", "query": long_query, "description": "d" * 2000}
        assert db_client.put(f"/api/hunting-queries/process_by_host_{n}", json=document).status_code == 201
    seed(db_session, test_settings)
    llm = ScriptedLLM()
    llm.queue_tool_turns([("list_hunting_catalog", {"platform": "defender"})],
                         {"reply": "Listed.", "needs_answer": False})
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: llm)

    run_id = db_client.post("/api/assistant/messages", json={"message": "What is saved?"}).json()["id"]
    run_worker_once(monkeypatch, test_settings)

    (step,) = db_client.get(f"/api/workflow-runs/{run_id}").json()["steps"]
    (call,) = step["trace"]["calls"]
    assert call["status"] == "ok"
    assert len(call["output"]["saved_queries"]) == 8
    assert all(len(query["description"]) == 200 for query in call["output"]["saved_queries"])


def test_the_catalogs_kql_rules_name_everything_the_checks_refuse():
    from app.hunting.kql_check import _DENIED_CALLS, _DENIED_WORDS, DEFENDER_FUNCTIONS
    from app.workflows.hunting_drafts import _KQL_RULES

    rules = " ".join(_KQL_RULES)
    missing = [name for name in [*_DENIED_WORDS, *(f"{call}(" for call in _DENIED_CALLS), *DEFENDER_FUNCTIONS]
               if name not in rules]
    assert missing == []


def test_the_catalogs_xql_rules_name_everything_the_checks_refuse():
    from app.hunting.xql_check import _DENIED
    from app.workflows.hunting_drafts import _XQL_RULES

    rules = " ".join(_XQL_RULES)
    assert [word for word in _DENIED if word not in rules] == []


def test_a_hunting_draft_is_refused_under_a_taken_name_and_repeats_the_checks_warnings(db_client, db_session,
                                                                                      test_settings):
    from datetime import UTC, datetime
    from sqlalchemy.orm import sessionmaker
    from app.workflows import build_registry
    from app.workflows.hunting_drafts import DraftHuntingQueryInput, draft_hunting_query
    from workflow_engine import ToolError

    assert db_client.put("/api/data-queries/articles_by_source", json=QUERY).status_code == 201
    registry = build_registry(sessionmaker(db_session.get_bind()), test_settings)
    now = datetime(2026, 12, 8, tzinfo=UTC)
    for taken, reason in (("get_article", "is the name of a tool built into the platform"),
                          ("articles_by_source", "is a saved data query")):
        try:
            draft_hunting_query(db_session, registry, test_settings,
                                DraftHuntingQueryInput(document={**HUNT, "name": taken}), "local", None, now)
        except ToolError as error:
            assert reason in str(error)
        else:
            raise AssertionError(f"a draft named {taken} was stored")

    narrow = test_settings.model_copy(update={"telemetry_tables": "AlertInfo"})
    drafted = draft_hunting_query(db_session, registry, narrow, DraftHuntingQueryInput(document=HUNT), "local", None, now)
    assert "The checks warn: query: DeviceProcessEvents is not in the telemetry inventory" in drafted.note


def test_the_catalog_refuses_a_table_it_does_not_have(db_session, test_settings):
    from app.workflows.hunting_drafts import ListHuntingCatalogInput, list_hunting_catalog
    from workflow_engine import ToolError

    try:
        list_hunting_catalog(db_session, test_settings, ListHuntingCatalogInput(tables=["Nope", "AlertInfo"]))
    except ToolError as error:
        assert "Not in the Defender XDR catalog: Nope" in str(error)
    else:
        raise AssertionError("an unknown table was listed")


def test_a_hunting_draft_over_a_saved_query_says_what_it_replaces(db_client, db_session, monkeypatch, test_settings):
    seed(db_session, test_settings)
    assert db_client.put("/api/hunting-queries/process_by_host", json=HUNT).status_code == 201
    llm = ScriptedLLM()
    llm.queue_tool_turns(
        [("draft_hunting_query", {"document": {**HUNT, "lookback_hours": 48}})],
        {"reply": "Drafted a change.", "needs_answer": False},
    )
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: llm)

    run_id = db_client.post("/api/assistant/messages", json={"message": "Look back two days"}).json()["id"]
    run_worker_once(monkeypatch, test_settings)

    (step,) = db_client.get(f"/api/workflow-runs/{run_id}").json()["steps"]
    assert "replaces version 1 of the saved query 'process_by_host'" in step["trace"]["calls"][0]["output"]["note"]
    (draft,) = db_client.get(f"/api/drafts?run_id={run_id}").json()
    assert (draft["base_version"], draft["latest_version"], draft["document"]["lookback_hours"]) == (1, 1, 48)


def test_a_skill_and_the_workflow_that_uses_it_are_drafted_in_one_exchange_and_saved_skill_first(
        db_client, db_session, monkeypatch, test_settings):
    from tests.test_workflow_skills_api import SKILL
    from workflow_engine.store import Draft

    seed(db_session, test_settings)
    skill = {**SKILL, "kind": "skill", "slug": "summarise-title"}
    flow = {**TITLE_WORKFLOW, "slug": "title-summary", "name": "Title summary", "steps": [
        *TITLE_WORKFLOW["steps"],
        {"id": "summary", "type": "skill", "skill": "summarise-title", "input": {"text": "$steps.article.output.title"}}]}

    def skill_draft_id() -> int:
        db_session.expire_all()
        return db_session.scalar(select(Draft.id).where(Draft.kind == "skill", Draft.slug == "summarise-title"))

    llm = ScriptedLLM()
    llm.queue_tool_turns(
        [("save_draft", {"kind": "skill", "document": skill, "note": "Summarises a title."})],
        [("save_draft", {"kind": "workflow", "document": flow})],  # without the skill draft: refused
        lambda: [("save_draft", {"kind": "workflow", "document": flow, "skill_drafts": [skill_draft_id()]})],
        {"reply": "Drafted summarise-title and title-summary: save the skill first.", "needs_answer": False},
    )
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: llm)

    run_id = db_client.post("/api/assistant/messages", json={"message": "Summarise an article's title"}).json()["id"]
    run_worker_once(monkeypatch, test_settings)

    (step,) = db_client.get(f"/api/workflow-runs/{run_id}").json()["steps"]
    calls = step["trace"]["calls"]
    assert [call["status"] for call in calls] == ["ok", "error", "ok"]
    assert "no saved skill 'summarise-title'" in calls[1]["error"]
    assert f"skill draft #{skill_draft_id()} ('summarise-title')" in calls[2]["output"]["note"]
    skill_draft, flow_draft = db_client.get(f"/api/drafts?run_id={run_id}").json()
    assert (skill_draft["kind"], flow_draft["kind"]) == ("skill", "workflow")

    # The workflow can't be saved before its skill; then it can.
    assert db_client.put("/api/workflows/title-summary", json=flow_draft["document"]).status_code == 422
    assert db_client.put("/api/skills/summarise-title", json=skill_draft["document"]).status_code == 201
    assert db_client.put("/api/workflows/title-summary", json=flow_draft["document"]).status_code == 201


def test_a_run_is_proposed_for_a_person_to_start_and_tenant_workflows_are_not_offered(db_client, db_session,
                                                                                       monkeypatch, test_settings):
    seed(db_session, test_settings)
    assert db_client.put("/api/workflows/article-title", json=TITLE_WORKFLOW).status_code == 201
    assert db_client.put("/api/hunting-queries/process_by_host", json=HUNT).status_code == 201
    hunt = {"slug": "host-hunt", "name": "Host hunt", "inputs": [{"name": "host", "type": "string"}],
            "steps": [{"id": "hunt", "type": "tool", "tool": "process_by_host", "input": {"host": "$input.host"}}]}
    assert db_client.put("/api/workflows/host-hunt", json=hunt).status_code == 201
    llm = ScriptedLLM()
    llm.queue_tool_turns(
        [("propose_run", {"workflow": "article-title", "input": {"article_id": 23}, "note": "Reads article 23."}),
         ("propose_run", {"workflow": "host-hunt", "input": {"host": "ws-1"}}),
         ("propose_run", {"workflow": "article-title", "input": {"article_id": "twenty-three"}})],
        {"reply": "Proposed article-title on article 23: start it with Run.", "needs_answer": False},
    )
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: llm)
    runs_before = count(db_session, Run)

    run_id = db_client.post("/api/assistant/messages", json={"message": "Run article-title on #23"}).json()["id"]
    run_worker_once(monkeypatch, test_settings)

    (step,) = db_client.get(f"/api/workflow-runs/{run_id}").json()["steps"]
    calls = step["trace"]["calls"]
    assert [call["status"] for call in calls] == ["ok", "error", "error"]
    assert "step 'hunt' calls 'process_by_host', which queries a security platform's tenant" in calls[1]["error"]
    assert "input.article_id" in calls[2]["error"]
    (proposal,) = db_client.get(f"/api/drafts?run_id={run_id}").json()
    assert (proposal["kind"], proposal["slug"], proposal["note"], proposal["base_version"], proposal["latest_version"]) == (
        "run_request", "article-title", "Reads article 23.", 1, 1)
    assert proposal["document"] == {"kind": "run_request", "workflow": "article-title", "version": 1,
                                    "input": {"article_id": 23}}
    db_session.expire_all()
    assert count(db_session, Run) == runs_before + 1  # only the assistant's own run: a proposal queues nothing

    # The person's click: the normal run route, with the proposed version and input.
    started = db_client.post("/api/workflows/article-title/runs", json={
        "version": proposal["document"]["version"], "input": proposal["document"]["input"]})
    assert (started.status_code, started.json()["input"], started.json()["workflow_version"]) == (
        202, {"article_id": 23}, 1)


def test_a_platform_read_inside_a_for_each_is_found_too(db_session, test_settings):
    from sqlalchemy.orm import sessionmaker
    from app.workflows.run_proposals import tenant_refusal
    from workflow_engine.definitions import WorkflowDefinition

    refuse = tenant_refusal(sessionmaker(db_session.get_bind()))
    nested = WorkflowDefinition.model_validate({
        "kind": "workflow", "slug": "alerts-each", "name": "Alerts each", "inputs": [{"name": "ids", "type": "array"}],
        "steps": [{"id": "each", "type": "for_each", "items": "$input.ids", "steps": [
            {"id": "alerts", "type": "tool", "tool": "defender_alerts", "input": {}}]}]})
    assert "step 'alerts' calls 'defender_alerts'" in refuse(nested)
    enrich = WorkflowDefinition.model_validate({
        "kind": "workflow", "slug": "enrich", "name": "Enrich", "inputs": [{"name": "items", "type": "array"}],
        "steps": [{"id": "each", "type": "for_each", "items": "$input.items", "steps": [
            {"id": "vt", "type": "tool", "tool": "virustotal_lookup",
             "input": {"indicator_type": "$item.type", "indicator": "$item.value"}}]}]})
    assert "step 'vt' calls 'virustotal_lookup', which sends indicators to an outside service" in refuse(enrich)
    assert refuse(WorkflowDefinition.model_validate({**TITLE_WORKFLOW, "kind": "workflow"})) is None


def test_every_registered_platform_read_and_the_assistant_itself_are_refused(db_session, test_settings):
    from sqlalchemy.orm import sessionmaker
    from app.hunting.calls import CallLog
    from app.hunting.reads import register_platform_reads
    from app.workflows.run_proposals import tenant_refusal
    from workflow_engine.definitions import WorkflowDefinition
    from workflow_engine.registry import ToolRegistry

    factory = sessionmaker(db_session.get_bind())
    reads = ToolRegistry()
    register_platform_reads(reads, {}, test_settings, CallLog(factory, test_settings))
    refuse = tenant_refusal(factory)
    for tool in reads:  # a read added later is refused without anyone updating a list
        flow = WorkflowDefinition.model_validate({"kind": "workflow", "slug": "reads", "name": "Reads", "steps": [
            {"id": "read", "type": "tool", "tool": tool.name, "input": {}}]})
        assert f"calls '{tool.name}'" in refuse(flow)
    assistant = WorkflowDefinition.model_validate({**TITLE_WORKFLOW, "kind": "workflow", "slug": "assistant"})
    assert "runs only from the assistant page" in refuse(assistant)


def test_a_message_from_the_editor_carries_the_open_workflow_and_its_draft_is_the_proposed_change(
        db_client, db_session, monkeypatch, test_settings):
    seed(db_session, test_settings)
    open_now = {**TITLE_WORKFLOW, "description": "Edited, not saved."}
    proposed = {**open_now, "description": "Reads one article by its number."}
    llm = ScriptedLLM()
    llm.queue_tool_turns([("save_draft", {"kind": "workflow", "document": proposed, "note": "Clearer description."})],
                         {"reply": "I changed the description.", "needs_answer": False})
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: llm)

    sent = db_client.post("/api/assistant/messages", json={"message": "Describe it better", "editing": {
        "document": json.dumps(open_now), "selected_step": "article", "problems": ["steps.0.input.article_id: required"]}})
    run_worker_once(monkeypatch, test_settings)

    run = db_client.get(f"/api/workflow-runs/{sent.json()['id']}").json()
    assert run["status"] == "succeeded", run["error"]
    assert run["input"]["editing"]["document"] == json.dumps(open_now)
    shown = llm.calls[0]["user"]
    assert "Edited, not saved." in shown and '"selected_step": "article"' in shown and "steps.0.input.article_id" in shown
    (draft,) = db_client.get(f"/api/drafts?run_id={run['id']}").json()
    assert (draft["slug"], draft["document"]["description"]) == ("article-title", "Reads one article by its number.")
    assert db_client.get("/api/workflows/article-title").status_code == 404


def test_an_assistant_saved_before_it_could_read_an_open_workflow_says_how_to_update_it(db_client, db_session, test_settings):
    seed(db_session, test_settings)
    old = db_client.get("/api/workflows/assistant").json()["document"]
    old["inputs"] = [given for given in old["inputs"] if given["name"] != "editing"]
    del old["steps"][0]["input"]["editing"]
    assert db_client.put("/api/workflows/assistant", json=old).status_code == 201

    refused = db_client.post("/api/assistant/messages", json={"message": "Change it", "editing": {"document": "{}"}})

    assert refused.status_code == 409
    assert "assistant.skill.json, then assistant.workflow.json" in refused.json()["detail"]["errors"][0]
    assert db_client.post("/api/assistant/messages", json={"message": "Anything"}).status_code == 202
    too_long = {"message": "x", "editing": {"document": "x" * 100_001}}
    assert db_client.post("/api/assistant/messages", json=too_long).status_code == 422


def test_how_many_messages_are_left_today(db_session, test_settings):
    seed(db_session, test_settings)
    with TestClient(create_app(test_settings.model_copy(update={"assistant_max_messages_per_day": 1}))) as client:
        assert client.get("/api/assistant/usage").json() == {"limit": 1, "left": 1}
        client.post("/api/assistant/messages", json={"message": "Hello"})
        assert client.get("/api/assistant/usage").json() == {"limit": 1, "left": 0}
