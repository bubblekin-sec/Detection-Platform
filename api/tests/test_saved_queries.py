"""Saved data queries (app/workflows/saved_queries.py): saved through the API, served as tools to workflows."""

from datetime import UTC, datetime

from sqlalchemy.orm import sessionmaker

from app.models import DataQueryVersion
from app.profiles.seed import latest_version, seed_profiles
from app.workflows import build_registry
from app.workflows.data_queries import validate_data_query
from workflow_engine import ToolContext
from tests.test_workflows_api import article, run_worker_once  # noqa: F401 (article is a fixture)

RECENT = {
    "description": "Articles fetched in the last `hours`, newest first.",
    "dataset": "articles",
    "input_schema": {"type": "object", "properties": {"hours": {"type": "integer", "minimum": 1, "maximum": 720}},
                     "required": ["hours"]},
    "where": [{"field": "fetched_at", "op": "within_hours", "value": "$input.hours"}],
    "select": ["id", "title", "source"],
    "order_by": [{"field": "fetched_at", "desc": True}],
}

READ_BACK = {
    "name": "Recent, read back",
    "inputs": [{"name": "hours", "type": "integer"}],
    "limits": {"token_budget": 1000},
    "steps": [
        {"id": "recent", "type": "tool", "tool": "recent_articles", "input": {"hours": "$input.hours"}},
        {"id": "first", "type": "tool", "tool": "get_article", "input": {"article_id": "$steps.recent.output.rows.0.id"}},
    ],
}


def test_a_saved_query_is_a_tool_a_workflow_runs_through_the_worker(db_client, article, monkeypatch, test_settings):
    saved = db_client.put("/api/data-queries/recent_articles", json=RECENT)
    assert saved.status_code == 201
    assert (saved.json()["name"], saved.json()["version"], saved.json()["author"]) == ("recent_articles", 1, "local")

    tools = {tool["name"]: tool for tool in db_client.get("/api/tools").json()}
    assert tools["recent_articles"]["for_agents"] is True
    assert tools["recent_articles"]["input_schema"]["required"] == ["hours"]

    saved_workflow = db_client.put("/api/workflows/recent-read-back", json=READ_BACK)
    assert saved_workflow.status_code == 201, saved_workflow.json()
    queued = db_client.post("/api/workflows/recent-read-back/runs", json={"input": {"hours": 24}})
    run_worker_once(monkeypatch, test_settings)  # the worker builds its own registry, after the save

    run = db_client.get(f"/api/workflow-runs/{queued.json()['id']}").json()
    assert (run["status"], run["error"]) == ("succeeded", None)
    recent, first = run["steps"]
    assert recent["output"] == {"query": "recent_articles", "version": 1, "row_count": 1, "truncated": False,
                                "rows": [{"id": article.id, "title": "Synthetic intrusion", "source": "synthetic"}]}
    assert first["output"]["title"] == "Synthetic intrusion"


def test_a_registry_built_before_a_save_serves_each_new_version(db_client, db_session, test_settings):
    registry = build_registry(sessionmaker(db_session.get_bind()), test_settings)  # as the worker's, at start-up
    assert registry.get("recent_articles") is None

    db_client.put("/api/data-queries/recent_articles", json=RECENT)
    assert registry.get("recent_articles").description == RECENT["description"]

    db_client.put("/api/data-queries/recent_articles", json={**RECENT, "description": "Newer wording."})
    assert registry.get("recent_articles").description == "Newer wording."
    assert [tool.name for tool in registry if tool.name == "recent_articles"] == ["recent_articles"]


def test_saving_again_versions_only_real_changes(db_client, db_session):
    assert db_client.put("/api/data-queries/recent_articles", json=RECENT).status_code == 201
    again = db_client.put("/api/data-queries/recent_articles", json={**RECENT, "name": "recent_articles"})
    assert (again.status_code, again.json()["version"]) == (200, 1)
    changed = db_client.put("/api/data-queries/recent_articles", json={**RECENT, "select": ["id"]})
    assert (changed.status_code, changed.json()["version"]) == (201, 2)

    assert [item["version"] for item in db_client.get("/api/data-queries/recent_articles/versions").json()] == [2, 1]
    assert db_client.get("/api/data-queries/recent_articles/versions/1").json()["document"]["select"] == [
        "id", "title", "source"]
    assert db_client.get("/api/data-queries/recent_articles").json()["version"] == 2
    assert db_client.get("/api/data-queries").json()[0] | {"updated_at": None} == {
        "name": "recent_articles", "hidden_by_built_in_tool": False, "description": RECENT["description"],
        "dataset": "articles", "latest_version": 2, "author": "local", "updated_at": None}
    assert db_client.get("/api/data-queries/recent_articles/versions/3").json()["detail"]["errors"] == [
        "Data query 'recent_articles' has no version 3; the latest is version 2."]
    assert db_client.get("/api/data-queries/nope/versions/1").json()["detail"]["errors"] == [
        "Data query 'nope' not found."]


def test_a_built_in_tools_name_is_refused(db_client, db_session):
    refused = db_client.put("/api/data-queries/article_stats", json=RECENT)

    assert refused.status_code == 422
    assert refused.json()["detail"]["errors"] == [
        "name: 'article_stats' is the name of a tool built into the platform; choose another"]
    assert db_client.get("/api/data-queries").json() == []


def test_an_invalid_query_is_refused_with_every_problem(db_client, db_session):
    refused = db_client.put("/api/data-queries/recent_articles", json={
        **RECENT, "select": ["content_text", "title"], "order_by": [{"field": "body"}], "limit": 0})

    assert refused.status_code == 422
    assert refused.json()["detail"]["errors"] == ["limit: Input should be greater than or equal to 1"]
    refused = db_client.put("/api/data-queries/recent_articles", json={
        **RECENT, "select": ["content_text", "title"], "order_by": [{"field": "body"}]})
    fields = "id, title, url, source, source_name, published_at, fetched_at, word_count, priority_score, scored, high_priority, extracted, finished_run"
    assert refused.json()["detail"]["errors"] == [
        f"select.0: no field 'content_text' in dataset 'articles'; available: {fields}",
        f"order_by.0.field: no field 'body' in dataset 'articles'; available: {fields}"]
    assert db_client.get("/api/data-queries/recent_articles").status_code == 404


def test_the_name_in_the_document_must_match_the_url(db_client, db_session):
    refused = db_client.put("/api/data-queries/recent_articles", json={**RECENT, "name": "other_name"})
    assert refused.json()["detail"]["errors"] == ["name: must be 'recent_articles', as in the URL"]


def test_a_workflow_referring_to_a_column_the_query_does_not_return_is_refused(db_client, db_session):
    db_client.put("/api/data-queries/recent_articles", json=RECENT)
    wrong = {**READ_BACK, "steps": [READ_BACK["steps"][0], {**READ_BACK["steps"][1], "input": {
        "article_id": "$steps.recent.output.rows.0.missing"}}]}

    refused = db_client.put("/api/workflows/recent-read-back", json=wrong)

    assert refused.status_code == 422
    assert refused.json()["detail"]["errors"] == [
        "steps.1.input.article_id: no field 'missing' in the output of step 'recent'"]


def test_an_aggregate_cannot_take_a_reserved_name(db_client, db_session):
    refused = db_client.put("/api/data-queries/counts", json={
        "description": "x", "dataset": "articles", "aggregates": [{"name": "json", "fn": "count"}]})
    assert refused.json()["detail"]["errors"] == ["aggregates.0.name: 'json' is reserved; choose another name"]


def test_a_concurrent_save_of_the_same_version_is_a_conflict(db_client, db_session, monkeypatch):
    from app.workflows import saved_queries

    db_client.put("/api/data-queries/recent_articles", json=RECENT)
    monkeypatch.setattr(saved_queries, "latest_query", lambda session, name: None)  # as if read before that save

    conflict = db_client.put("/api/data-queries/recent_articles", json={**RECENT, "select": ["id"]})

    assert conflict.status_code == 409
    assert conflict.json()["detail"]["errors"] == [
        "'recent_articles' was saved by someone else at the same time. Save again."]


def test_a_built_in_tool_that_takes_a_saved_name_wins_and_the_query_says_so(db_client, db_session, caplog):
    from workflow_engine import Tool

    db_client.put("/api/data-queries/recent_articles", json=RECENT)
    registry = db_client.app.state.workflow_registry
    built_in = registry.get("get_article")
    registry.register(Tool("recent_articles", "Now built in.", built_in.input_model, built_in.output_model,
                           built_in.run))

    assert registry.get("recent_articles").description == "Now built in."
    assert [tool.description for tool in registry if tool.name == "recent_articles"] == ["Now built in."]
    assert "is hidden by another tool of the same name" in caplog.text
    assert db_client.get("/api/data-queries").json()[0]["hidden_by_built_in_tool"] is True
    assert db_client.get("/api/data-queries/recent_articles").json()["hidden_by_built_in_tool"] is True


def test_a_saved_query_that_can_no_longer_be_served_never_breaks_the_tool_list(db_client, db_session, monkeypatch,
                                                                              caplog):
    from app.workflows import saved_queries

    db_client.put("/api/data-queries/recent_articles", json=RECENT)

    def broken(query):
        raise TypeError("a dataset changed")

    monkeypatch.setattr(saved_queries, "output_model", broken)
    db_client.app.state.workflow_registry._built.clear()

    tools = [tool["name"] for tool in db_client.get("/api/tools").json()]
    assert "get_article" in tools and "recent_articles" not in tools
    assert "can't be served" in caplog.text


def test_a_saved_query_with_profile_fields_reports_the_profile_version_it_read(db_client, db_session, test_settings):
    seed_profiles(db_session)
    version = latest_version(db_session, "detection")
    saved = db_client.put("/api/data-queries/priority_counts", json={
        "description": "Articles by whether they are high priority.", "dataset": "articles", "profile": "detection",
        "group_by": ["high_priority"], "aggregates": [{"name": "n", "fn": "count"}]})
    assert saved.status_code == 201, saved.json()
    tool = build_registry(sessionmaker(db_session.get_bind()), test_settings).get("priority_counts")

    output = tool.run(tool.input_model.model_validate({}), ToolContext(run_id=1, step_id="q")).model_dump()

    assert output["profile"] == {"slug": "detection", "version": version.version,
                                 "priority_threshold": version.definition["priority"]["threshold"]}
    assert "profile" in tool.output_model.model_fields  # a workflow may refer to it


def test_a_query_naming_a_profile_that_does_not_exist_is_refused(db_client, db_session):
    refused = db_client.put("/api/data-queries/scored_counts", json={
        "description": "Scored articles.", "dataset": "articles", "profile": "detecton",
        "group_by": ["scored"], "aggregates": [{"name": "n", "fn": "count"}]})
    assert (refused.status_code, refused.json()["detail"]["errors"]) == (422, ["profile: no profile 'detecton'"])
    assert db_client.get("/api/data-queries/scored_counts").status_code == 404


def test_a_document_saved_before_a_key_was_added_still_matches_an_identical_save(db_client, db_session):
    stored = validate_data_query({"name": "recent_articles", **RECENT}).model_dump(mode="json")
    del stored["profile"]  # as 6.3 stored it
    db_session.add(DataQueryVersion(name="recent_articles", version=1, document=stored, author="local",
                                    created_at=datetime.now(UTC)))
    db_session.commit()

    again = db_client.put("/api/data-queries/recent_articles", json=RECENT)

    assert (again.status_code, again.json()["version"]) == (200, 1)


def test_checking_a_query_explains_what_saving_approves_and_saves_nothing(db_client, db_session):
    checked = db_client.post("/api/data-queries/recent_articles/validate", json=RECENT)

    assert checked.status_code == 200, checked.json()
    explanation = checked.json()["explanation"]
    assert explanation["dataset"]["name"] == "articles"
    reads = {item["field"]: item for item in explanation["reads"]}
    assert list(reads) == ["fetched_at", "id", "title", "source"]
    assert (reads["title"]["untrusted"], reads["title"]["returned"]) == (True, True)
    assert (reads["fetched_at"]["untrusted"], reads["fetched_at"]["returned"]) == (False, False)
    assert explanation["filters"] == ["fetched_at is within the last N hours, where N is the input hours"]
    assert explanation["shape"] == "One row per matching article."
    assert explanation["order"] == "Ordered by fetched_at, newest first."
    assert [(c["name"], c["type"], c["nullable"]) for c in explanation["columns"]] == [
        ("id", "integer", False), ("title", "string", False), ("source", "string", False)]
    assert (explanation["row_cap"], explanation["role"], explanation["profile"]) == (200, "data_query_reader", None)
    assert (explanation["latest_version"], explanation["used_by"]) == (None, {"workflows": [], "skills": []})
    assert db_client.get("/api/data-queries/recent_articles").status_code == 404


def test_checking_refuses_what_saving_refuses(db_client, db_session):
    invalid = db_client.post("/api/data-queries/recent_articles/validate", json={**RECENT, "select": ["content_text"]})
    assert invalid.status_code == 422
    assert any(error.startswith("select.0: no field 'content_text'") for error in invalid.json()["detail"]["errors"])
    built_in = db_client.post("/api/data-queries/get_article/validate", json=RECENT)
    assert built_in.status_code == 422
    assert built_in.json()["detail"]["errors"] == [
        "name: 'get_article' is the name of a tool built into the platform; choose another"]
    renamed = db_client.post("/api/data-queries/recent_articles/validate", json={**RECENT, "name": "other_name"})
    assert renamed.json()["detail"]["errors"] == ["name: must be 'recent_articles', as in the URL"]


def test_a_checked_query_names_its_callers_and_the_tool_list_its_version(db_client, db_session):
    assert db_client.put("/api/data-queries/recent_articles", json=RECENT).status_code == 201
    assert db_client.put("/api/workflows/recent-read-back", json=READ_BACK).status_code == 201
    assert db_client.put("/api/skills/recent-reader", json={
        "name": "Recent reader", "instructions": "Read recent articles.", "model_tier": "fast",
        "input_schema": {"type": "object", "required": ["hours"], "properties": {"hours": {"type": "integer"}}},
        "output_schema": {"type": "object", "required": ["note"], "properties": {"note": {"type": "string"}}},
        "allowed_tools": ["recent_articles"],
        "limits": {"max_output_tokens": 500, "max_turns": 3, "max_step_tokens": 9000}}).status_code == 201

    explanation = db_client.post("/api/data-queries/recent_articles/validate",
                                 json={**RECENT, "limit": 10}).json()["explanation"]

    assert explanation["latest_version"] == 1
    assert explanation["used_by"] == {"workflows": ["recent-read-back"], "skills": ["recent-reader"]}
    tools = {tool["name"]: tool for tool in db_client.get("/api/tools").json()}
    assert (tools["recent_articles"]["data_query_version"], tools["get_article"]["data_query_version"]) == (1, None)


def test_a_checked_profile_query_says_which_version_and_threshold_it_reads(db_client, db_session):
    seed_profiles(db_session)
    version = latest_version(db_session, "detection")
    explanation = db_client.post("/api/data-queries/priority_counts/validate", json={
        "description": "High-priority articles by source.", "dataset": "articles", "profile": "detection",
        "where": [{"field": "high_priority", "op": "eq", "value": True}],
        "group_by": ["source"], "aggregates": [{"name": "extracted", "fn": "count_true", "field": "extracted"},
                                               {"name": "articles", "fn": "count"}]}).json()["explanation"]

    assert explanation["profile"] == {"slug": "detection", "version": version.version,
                                      "priority_threshold": version.definition["priority"]["threshold"]}
    assert explanation["filters"] == ["high_priority is true"]
    assert explanation["shape"] == "One row per distinct source, over the matching articles."
    assert [(c["name"], c["source"]) for c in explanation["columns"]] == [
        ("source", "the grouped field"), ("extracted", "number where extracted is true"),
        ("articles", "number of matching articles")]
    assert {item["field"]: item["profile"] for item in explanation["reads"]} == {
        "high_priority": True, "source": False, "extracted": True}


def _explained(db_client, document):
    checked = db_client.post(f"/api/data-queries/{document.get('name', 'probe_query')}/validate",
                             json={"name": "probe_query", **document})
    assert checked.status_code == 200, checked.json()
    return checked.json()["explanation"]


def test_an_untrusted_field_is_returned_only_when_its_values_reach_the_rows(db_client, db_session):
    explanation = _explained(db_client, {
        "description": "Titles per source.", "dataset": "articles", "group_by": ["source"],
        "aggregates": [{"name": "titles", "fn": "count_distinct", "field": "title"},
                       {"name": "last_url", "fn": "max", "field": "url"}]})

    reads = {item["field"]: (item["untrusted"], item["returned"]) for item in explanation["reads"]}
    assert reads == {"source": (False, True), "title": (True, False), "url": (True, True)}


def test_the_row_limit_says_when_truncated_is_set_as_a_run_sets_it(db_client, db_session):
    base = {"description": "Ids.", "dataset": "articles", "select": ["id"]}
    assert _explained(db_client, {**base, "limit": 50})["rows"] == (
        "Returns at most 50 rows, its own limit; `truncated` stays false even when more match.")
    assert _explained(db_client, {**base, "limit": 500})["rows"] == (
        "Its limit of 500 is above the platform cap: returns at most 200 rows, and the result says `truncated` "
        "when more match.")
    unlimited = _explained(db_client, base)
    assert unlimited["rows"] == "Returns at most 200 rows, the platform cap; the result says `truncated` when more match."
    assert unlimited["no_filters"] == "None: it reads every article in the dataset, up to the row cap."


def test_grouped_order_words_follow_the_result_column(db_client, db_session):
    explanation = _explained(db_client, {
        "description": "Latest fetch per source.", "dataset": "articles", "group_by": ["source"],
        "aggregates": [{"name": "last_seen", "fn": "max", "field": "fetched_at"}, {"name": "fetched_at", "fn": "count"}],
        "where": [{"field": "published_at", "op": "is_null", "value": False},
                  {"field": "source", "op": "in", "value": ["a", "b"]},
                  {"field": "fetched_at", "op": "gte", "value": "2026-12-01T00:00:00Z"}],
        "order_by": [{"field": "last_seen", "desc": True}, {"field": "fetched_at", "desc": True}]})

    assert explanation["order"] == "Ordered by last_seen, newest first, then fetched_at, highest first."
    assert explanation["filters"] == ["published_at is not empty", "source is one of 'a', 'b'",
                                      "fetched_at is at or after '2026-12-01T00:00:00Z'"]
    assert explanation["no_filters"] is None
    assert [(c["name"], c["source"]) for c in explanation["columns"]][1:] == [
        ("last_seen", "latest fetched_at"), ("fetched_at", "number of matching articles")]
