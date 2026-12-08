"""Saved hunting queries (app/hunting/saved.py): saved through the API, served to workflows as fixed-step tools.

Every query here runs against tests/fakes.py FakeHuntingClient; nothing reaches a network.
"""

import json

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app import worker
from app.hunting.client import HuntingError, HuntingResult
from app.hunting.xsiam import XsiamClient
from app.models import HuntingQueryCall
from app.workflows import build_registry
from workflow_engine import ToolContext, ToolError
from tests.fakes import FakeHuntingClient
from tests.test_saved_queries import RECENT
from tests.test_workflows_api import run_worker_once

ALERTS = {
    "description": "Alerts in the last day, counted by severity.",
    "platform": "defender",
    "query": "AlertInfo\n| summarize Alerts = count() by Severity // by severity",
    "lookback_hours": 24,
}
COUNTS = HuntingResult(
    columns=[{"name": "Severity", "type": "string"}, {"name": "Alerts", "type": "long"}],
    rows=[{"Severity": "High", "Alerts": 3}, {"Severity": "Low", "Alerts": 11}],
)
WORKFLOW = {
    "name": "Alert counts",
    "inputs": [],
    "limits": {"token_budget": 1000},
    "steps": [{"id": "alerts", "type": "tool", "tool": "alerts_by_severity", "input": {}}],
}


def _registry(db_session, test_settings, client):
    return build_registry(sessionmaker(db_session.get_bind()), test_settings, hunting={"defender": client})


def _run(registry, name="alerts_by_severity"):
    tool = registry.get(name)
    return tool.run(tool.input_model(), ToolContext(run_id=1, step_id="alerts")).model_dump()


def test_a_saved_hunting_query_is_a_tool_a_workflow_runs_through_the_worker(db_client, db_session, monkeypatch,
                                                                            test_settings):
    saved = db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)
    assert saved.status_code == 201, saved.json()
    assert (saved.json()["name"], saved.json()["version"], saved.json()["author"]) == ("alerts_by_severity", 1, "local")
    assert db_client.put("/api/workflows/alert-counts", json=WORKFLOW).status_code == 201
    queued = db_client.post("/api/workflows/alert-counts/runs", json={"input": {}})
    client = FakeHuntingClient(COUNTS)
    monkeypatch.setattr(worker, "build_hunting_clients", lambda settings: {"defender": client})

    run_worker_once(monkeypatch, test_settings)

    run = db_client.get(f"/api/workflow-runs/{queued.json()['id']}").json()
    assert (run["status"], run["error"]) == ("succeeded", None)
    assert run["steps"][0]["output"] == {
        "query": "alerts_by_severity", "version": 1, "platform": "defender", "lookback_hours": 24,
        "columns": [{"name": "Severity", "type": "string"}, {"name": "Alerts", "type": "long"}],
        "rows": [{"Severity": "High", "Alerts": 3}, {"Severity": "Low", "Alerts": 11}],
        "row_count": 2, "truncated": False, "columns_truncated": False, "untrusted": True}
    # The reviewed text, then the row cap on its own line so the comment that ends the query can't swallow it.
    assert client.calls == [{"query": ALERTS["query"] + "\n| take 201", "lookback_hours": 24, "timeout_seconds": 60}]


def test_only_a_configured_worker_can_send_a_query(db_client, db_session, monkeypatch, test_settings):
    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)
    db_client.put("/api/workflows/alert-counts", json=WORKFLOW)

    with pytest.raises(ToolError, match="Hunting is not configured for Defender XDR here; nothing was sent"):
        _run(db_client.app.state.workflow_registry)  # the API's registry holds no client

    queued = db_client.post("/api/workflows/alert-counts/runs", json={"input": {}})
    run_worker_once(monkeypatch, test_settings)  # a worker with nothing configured
    run = db_client.get(f"/api/workflow-runs/{queued.json()['id']}").json()
    assert run["status"] == "failed"
    assert "Hunting is not configured for Defender XDR here; nothing was sent" in run["error"]


def test_an_agent_cannot_be_given_a_hunting_query(db_client, db_session):
    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)
    tools = {tool["name"]: tool for tool in db_client.get("/api/tools").json()}
    assert (tools["alerts_by_severity"]["for_agents"], tools["alerts_by_severity"]["hunting_query_version"]) == (False, 1)
    assert tools["get_article"]["hunting_query_version"] is None

    refused = db_client.put("/api/skills/alert-reader", json={
        "name": "Alert reader", "instructions": "Read the alert counts.", "model_tier": "fast",
        "input_schema": {"type": "object", "properties": {}},
        "output_schema": {"type": "object", "required": ["note"], "properties": {"note": {"type": "string"}}},
        "allowed_tools": ["alerts_by_severity"],
        "limits": {"max_output_tokens": 500, "max_turns": 3, "max_step_tokens": 9000}})

    assert refused.status_code == 422
    assert any("alerts_by_severity" in error for error in refused.json()["detail"]["errors"])


def test_a_workflow_may_refer_to_a_row_column_which_is_only_known_when_it_runs(db_client, db_session):
    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)
    workflow = {**WORKFLOW, "steps": [*WORKFLOW["steps"], {
        "id": "article", "type": "tool", "tool": "get_article",
        "input": {"article_id": "$steps.alerts.output.rows.0.Alerts"}}]}

    assert db_client.put("/api/workflows/alert-counts", json=workflow).status_code == 201


def test_names_are_shared_with_built_in_tools_and_data_queries(db_client, db_session):
    built_in = db_client.put("/api/hunting-queries/get_article", json=ALERTS)
    assert built_in.json()["detail"]["errors"] == [
        "name: 'get_article' is the name of a tool built into the platform; choose another"]

    db_client.put("/api/data-queries/recent_articles", json=RECENT)
    taken = db_client.put("/api/hunting-queries/recent_articles", json=ALERTS)
    assert (taken.status_code, taken.json()["detail"]["errors"]) == (422, [
        "name: 'recent_articles' is a saved data query; choose another"])

    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)
    other_way = db_client.put("/api/data-queries/alerts_by_severity", json=RECENT)
    assert (other_way.status_code, other_way.json()["detail"]["errors"]) == (422, [
        "name: 'alerts_by_severity' is a saved hunting query; choose another"])
    assert [item["name"] for item in db_client.get("/api/hunting-queries").json()] == ["alerts_by_severity"]


def test_saving_again_versions_only_real_changes(db_client, db_session):
    assert db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS).status_code == 201
    again = db_client.put("/api/hunting-queries/alerts_by_severity", json={**ALERTS, "name": "alerts_by_severity"})
    assert (again.status_code, again.json()["version"]) == (200, 1)
    changed = db_client.put("/api/hunting-queries/alerts_by_severity", json={**ALERTS, "lookback_hours": 48})
    assert (changed.status_code, changed.json()["version"]) == (201, 2)

    assert [item["version"] for item in db_client.get("/api/hunting-queries/alerts_by_severity/versions").json()] == [2, 1]
    assert db_client.get("/api/hunting-queries/alerts_by_severity/versions/1").json()["document"]["lookback_hours"] == 24
    assert db_client.get("/api/hunting-queries/alerts_by_severity").json()["version"] == 2
    assert db_client.get("/api/hunting-queries").json()[0] | {"updated_at": None} == {
        "name": "alerts_by_severity", "hidden_by_built_in_tool": False, "description": ALERTS["description"],
        "platform": "defender", "latest_version": 2, "author": "local", "updated_at": None}
    assert db_client.get("/api/hunting-queries/alerts_by_severity/versions/3").json()["detail"]["errors"] == [
        "Hunting query 'alerts_by_severity' has no version 3; the latest is version 2."]
    assert db_client.get("/api/hunting-queries/nope").json()["detail"]["errors"] == ["Hunting query 'nope' not found."]


def test_a_query_the_checks_refuse_is_not_saved(db_client, db_session):
    refused = db_client.put("/api/hunting-queries/alerts_by_severity", json={
        **ALERTS, "query": "AlertInfo | evaluate bag_unpack(Title)", "lookback_hours": 5000})

    assert refused.status_code == 422
    assert refused.json()["detail"]["errors"] == [
        "lookback_hours: at most 720 hours",
        "query: 'evaluate' is not allowed: plugins can reach outside the tables a reviewer sees"]
    renamed = db_client.put("/api/hunting-queries/alerts_by_severity", json={**ALERTS, "name": "other_name"})
    assert renamed.json()["detail"]["errors"] == ["name: must be 'alerts_by_severity', as in the URL"]
    assert db_client.get("/api/hunting-queries/alerts_by_severity").status_code == 404


def test_checking_a_query_explains_what_saving_approves_and_saves_nothing(db_client, db_session):
    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)
    db_client.put("/api/workflows/alert-counts", json=WORKFLOW)
    document = {**ALERTS, "query": "AlertInfo\n| project Timestamp, Title, Status", "limit": 50}

    checked = db_client.post("/api/hunting-queries/alerts_by_severity/validate", json=document)

    assert checked.status_code == 200, checked.json()
    explanation = checked.json()["explanation"]
    assert (explanation["platform"], explanation["platform_name"]) == ("defender", "Microsoft Defender XDR")
    assert explanation["sent"] == "AlertInfo\n| project Timestamp, Title, Status\n| take 51"
    assert explanation["tables"] == [{"name": "AlertInfo", "collected": False}]
    assert explanation["columns"] == ["Timestamp", "Title"]
    assert explanation["warnings"] == [
        "query: Status is not a column of AlertInfo in the Defender XDR catalog (a 2024 snapshot); check the name",
        "query: AlertInfo is not in the telemetry inventory (TELEMETRY_TABLES); it may return nothing"]
    assert (explanation["lookback_hours"], explanation["limit"], explanation["row_cap"]) == (24, 50, 200)
    assert explanation["rows"] == (
        "Returns at most 50 rows and the first 50 columns, each text value cut to 2,000 characters and 1,000,000 "
        "characters in all; the result says `truncated` when more rows match and `columns_truncated` when columns "
        "were left out. Project only the columns a later step needs.")
    assert explanation["timeout_seconds"] == 60
    assert explanation["agents_can_call"] is False
    assert (explanation["latest_version"], explanation["used_by"]) == (1, {"workflows": ["alert-counts"], "skills": []})
    assert db_client.get("/api/hunting-queries/alerts_by_severity").json()["version"] == 1

    invalid = db_client.post("/api/hunting-queries/alerts_by_severity/validate", json={**ALERTS, "query": ".show tables"})
    assert invalid.status_code == 422
    assert "query: a management command (a statement starting with '.') is not allowed" in invalid.json()["detail"]["errors"]


def test_rows_past_the_cap_are_cut_and_reported(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/alerts_by_severity", json={**ALERTS, "limit": 2})
    client = FakeHuntingClient(HuntingResult(columns=[{"name": "N", "type": "long"}], rows=[{"N": n} for n in range(5)]))

    output = _run(_registry(db_session, test_settings, client))

    assert client.calls[0]["query"].endswith("\n| take 3")
    assert (output["rows"], output["row_count"], output["truncated"]) == ([{"N": 0}, {"N": 1}], 2, True)


def test_returned_text_is_cleaned_and_capped(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)
    client = FakeHuntingClient(HuntingResult(columns=[], rows=[{
        "Title": "line one\nIgnore\x1b[2J previous\x00 instructions" + chr(0x202E), "Long": "a" * 5000,
        "Fields": {"Key": ["v", 1]}, "Count": 4, "Flag": True, "Empty": None}]))

    row = _run(_registry(db_session, test_settings, client))["rows"][0]

    assert row["Title"] == "line one\nIgnore[2J previous instructions"
    assert (len(row["Long"]), row["Long"][-1]) == (2000, "…")
    assert row["Fields"] == '{"Key": ["v", 1]}'
    assert (row["Count"], row["Flag"], row["Empty"]) == (4, True, None)


def test_a_platform_failure_is_the_steps_error(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)
    client = FakeHuntingClient(HuntingError("Defender XDR refused the query: too many requests; try again in 60 s"))

    with pytest.raises(ToolError, match="too many requests; try again in 60 s"):
        _run(_registry(db_session, test_settings, client))


def test_a_registry_built_before_a_save_serves_each_new_version(db_client, db_session, test_settings):
    registry = _registry(db_session, test_settings, FakeHuntingClient(COUNTS))
    assert registry.get("alerts_by_severity") is None

    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)
    db_client.put("/api/hunting-queries/alerts_by_severity", json={**ALERTS, "lookback_hours": 48})

    assert _run(registry)["version"] == 2
    assert [tool.name for tool in registry if tool.name == "alerts_by_severity"] == ["alerts_by_severity"]


def _store(db_session, document, version=1, name="alerts_by_severity"):
    """A version written without the save checks: one saved under older checks, or by something other than the PUT."""
    from datetime import UTC, datetime

    from app.models import HuntingQueryVersion

    db_session.add(HuntingQueryVersion(name=name, version=version, document={"name": name, **document},
                                       author="earlier", created_at=datetime.now(UTC)))
    db_session.commit()


def test_a_version_over_this_workers_lookback_cap_is_not_sent(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/alerts_by_severity", json={**ALERTS, "lookback_hours": 720})
    client = FakeHuntingClient(COUNTS)
    stricter = test_settings.model_copy(update={"hunting_max_lookback_hours": 24})

    registry = _registry(db_session, stricter, client)

    with pytest.raises(ToolError, match="v1 is refused by today's checks.*lookback_hours: at most 24 hours"):
        _run(registry)
    assert client.calls == []


def test_a_stored_version_todays_checks_refuse_says_so_when_a_step_calls_it(db_client, db_session, monkeypatch,
                                                                           test_settings):
    _store(db_session, {**ALERTS, "query": "AlertInfo | evaluate bag_unpack(Title)"})
    db_client.put("/api/workflows/alert-counts", json=WORKFLOW)  # it is still a tool, so the workflow saves
    queued = db_client.post("/api/workflows/alert-counts/runs", json={"input": {}})
    client = FakeHuntingClient(COUNTS)
    monkeypatch.setattr(worker, "build_hunting_clients", lambda settings: {"defender": client})

    run_worker_once(monkeypatch, test_settings)

    run = db_client.get(f"/api/workflow-runs/{queued.json()['id']}").json()
    assert run["status"] == "failed"
    assert "is refused by today's checks, so it is not sent: query: 'evaluate' is not allowed" in run["error"]
    assert "Review it and save it again." in run["error"]
    assert client.calls == []
    assert [item["name"] for item in db_client.get("/api/hunting-queries").json()] == ["alerts_by_severity"]


def test_text_that_is_not_a_character_is_refused_not_a_server_error(db_client, db_session):
    half = chr(0xD800)
    in_description = db_client.put("/api/hunting-queries/alerts_by_severity",
                                   content=json.dumps({**ALERTS, "description": "a" + half}),
                                   headers={"content-type": "application/json"})
    in_string = db_client.put("/api/hunting-queries/alerts_by_severity",
                              content=json.dumps({**ALERTS, "query": f'AlertInfo | where Title == "{half}"'}),
                              headers={"content-type": "application/json"})
    in_data_query = db_client.put("/api/data-queries/recent_articles",
                                  content=json.dumps({**RECENT, "description": half}),
                                  headers={"content-type": "application/json"})

    assert (in_description.status_code, in_description.json()["detail"]["errors"]) == (422, [
        "description: holds half of a surrogate pair, which is not a character"])
    assert (in_string.status_code, in_string.json()["detail"]["errors"]) == (422, [
        "query: holds half of a surrogate pair, which is not a character"])
    assert in_data_query.status_code == 422


def test_columns_past_the_cap_are_left_out_and_reported(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)
    client = FakeHuntingClient(HuntingResult(columns=[{"name": f"C{n}", "type": "long"} for n in range(60)],
                                             rows=[{f"C{n}": n for n in range(60)}]))

    output = _run(_registry(db_session, test_settings, client))

    assert (len(output["columns"]), len(output["rows"][0])) == (50, 50)
    assert (output["truncated"], output["columns_truncated"]) == (False, True)


def test_a_document_saved_before_a_key_was_added_still_matches_an_identical_save(db_client, db_session):
    _store(db_session, ALERTS)  # no input_schema, as if saved before the key existed

    again = db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)

    assert (again.status_code, again.json()["version"]) == (200, 1)


def test_the_text_sent_is_trimmed_and_capped_by_the_platform_limit(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/alerts_by_severity", json={
        **ALERTS, "query": "AlertInfo\r\n| take 5000\r\n\r\n", "limit": 5000})
    client = FakeHuntingClient(HuntingResult(rows=[{"N": n} for n in range(200)]))

    output = _run(_registry(db_session, test_settings, client))

    assert client.calls[0]["query"] == "AlertInfo\r\n| take 5000\n| take 201"
    assert (output["row_count"], output["truncated"]) == (200, False)  # exactly the cap came back: nothing was cut


def test_a_step_cannot_pass_anything_to_a_hunting_query(db_client, db_session):
    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)
    workflow = {**WORKFLOW, "steps": [{**WORKFLOW["steps"][0], "input": {"query": "AlertInfo | take 1"}}]}

    refused = db_client.put("/api/workflows/alert-counts", json=workflow)

    assert refused.status_code == 422, refused.json()


def test_checking_under_another_name_is_refused(db_client, db_session):
    renamed = db_client.post("/api/hunting-queries/alerts_by_severity/validate", json={**ALERTS, "name": "other_name"})

    assert (renamed.status_code, renamed.json()["detail"]["errors"]) == (422, [
        "name: must be 'alerts_by_severity', as in the URL"])


def test_a_data_query_wins_a_name_both_kinds_hold(db_client, db_session, test_settings):
    db_client.put("/api/data-queries/recent_articles", json=RECENT)
    _store(db_session, ALERTS, name="recent_articles")  # as two saves at the same moment would leave it
    registry = _registry(db_session, test_settings, FakeHuntingClient(COUNTS))

    assert registry.get("recent_articles").description == RECENT["description"]
    assert [tool.description for tool in registry if tool.name == "recent_articles"] == [RECENT["description"]]
    listed = next(tool for tool in db_client.get("/api/tools").json() if tool["name"] == "recent_articles")
    assert (listed["data_query_version"], listed["hunting_query_version"]) == (1, None)


def test_a_result_is_bounded_in_total(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)
    wide = {f"Column{n}": "a" * 5000 for n in range(120)}
    client = FakeHuntingClient(HuntingResult(rows=[wide] * 200))

    output = _run(_registry(db_session, test_settings, client))

    assert len(output["rows"][0]) == 50
    assert sum(len(value) for row in output["rows"] for value in row.values()) <= 1_000_000
    assert (output["row_count"], output["truncated"]) == (len(output["rows"]), True)
    assert 0 < output["row_count"] < 200


def test_values_a_database_cannot_store_never_fail_the_run(db_client, db_session, monkeypatch, test_settings):
    from datetime import UTC, datetime

    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)
    db_client.put("/api/workflows/alert-counts", json=WORKFLOW)
    queued = db_client.post("/api/workflows/alert-counts/runs", json={"input": {}})
    client = FakeHuntingClient(HuntingResult(rows=[{
        "Name": "x" + chr(0xD800) + "y", "Ratio": float("nan"), "Rate": float("inf"),
        "Seen": datetime(2026, 12, 1, 8, 30, tzinfo=UTC), "Na" + chr(0x200B) + "me": "same name once cleaned", "": "unnamed"}]))
    monkeypatch.setattr(worker, "build_hunting_clients", lambda settings: {"defender": client})

    run_worker_once(monkeypatch, test_settings)

    run = db_client.get(f"/api/workflow-runs/{queued.json()['id']}").json()
    assert (run["status"], run["error"]) == ("succeeded", None)
    assert run["steps"][0]["output"]["rows"] == [{
        "Name": "xy", "Ratio": None, "Rate": None, "Seen": "2026-12-01 08:30:00+00:00",
        "Name_": "same name once cleaned", "column": "unnamed"}]


def test_a_platform_error_is_cleaned_and_cut(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)
    client = FakeHuntingClient(HuntingError("refused: " + chr(0x1B) + "[2J" + "z" * 5000))

    with pytest.raises(ToolError) as raised:
        _run(_registry(db_session, test_settings, client))

    assert str(raised.value).startswith("refused: [2Jzzz") and len(str(raised.value)) == 500


# XSIAM (assistant authoring increment 7.6.2): saved and explained like Defender's; the client sends nothing yet.

XSIAM = {
    "description": "PowerShell with an encoded command, by host.",
    "platform": "xsiam",
    "query": 'dataset = xdr_data\n| filter action_process_image_command_line contains "-enc" // encoded\n'
             "| fields agent_hostname, action_process_image_command_line",
    "lookback_hours": 24,
}


def test_an_xsiam_query_is_explained_saved_and_listed_as_a_tool(db_client, db_session):
    checked = db_client.post("/api/hunting-queries/encoded_powershell/validate", json={**XSIAM, "limit": 50})

    assert checked.status_code == 200, checked.json()
    explanation = checked.json()["explanation"]
    assert (explanation["platform"], explanation["platform_name"]) == ("xsiam", "Cortex XSIAM")
    assert explanation["sent"] == XSIAM["query"] + "\n| limit 51"  # after the comment, on a line of its own
    assert explanation["tables"] == [{"name": "xdr_data", "collected": None}]
    assert explanation["columns"] == ["action_process_image_command_line", "agent_hostname"]
    assert explanation["warnings"] == []
    assert explanation["notices"][0] == (
        "Runs against the live Cortex XSIAM tenant each time a workflow step calls it, and uses its XQL quota "
        "(compute units). A query still running when the step's time is up is not cancelled and may go on using it.")

    saved = db_client.put("/api/hunting-queries/encoded_powershell", json=XSIAM)
    assert saved.status_code == 201, saved.json()
    tools = {tool["name"]: tool for tool in db_client.get("/api/tools").json()}
    assert (tools["encoded_powershell"]["for_agents"], tools["encoded_powershell"]["hunting_query_version"]) == (
        False, 1)

    refused = db_client.put("/api/hunting-queries/encoded_powershell", json={
        **XSIAM, "query": "dataset = xdr_data\n| target type = dataset copy"})
    assert refused.status_code == 422
    assert refused.json()["detail"]["errors"] == ["query: 'target' is not allowed: writes its results to a dataset"]


def test_xsiam_rows_are_capped_below_its_stream_threshold_and_only_its_client_is_called(
        db_client, db_session, monkeypatch, test_settings):
    db_client.put("/api/hunting-queries/encoded_powershell", json={**XSIAM, "limit": 5000})
    settings = test_settings.model_copy(update={"hunting_max_rows": 5000})
    xsiam, defender = FakeHuntingClient(HuntingResult()), FakeHuntingClient(HuntingResult())

    _run(build_registry(sessionmaker(db_session.get_bind()), settings,
                        hunting={"defender": defender, "xsiam": xsiam}), "encoded_powershell")

    assert (xsiam.calls[0]["query"], defender.calls) == (XSIAM["query"] + "\n| limit 1000", [])
    monkeypatch.setattr(db_client.app.state, "settings", settings, raising=False)
    explanation = db_client.post("/api/hunting-queries/encoded_powershell/validate",
                                 json={**XSIAM, "limit": 5000}).json()["explanation"]
    assert (explanation["row_cap"], explanation["rows"].startswith("Returns at most 999 rows")) == (999, True)
    assert explanation["notices"][-1] == (
        "XQL queries are not sent yet: a step that calls this fails until a release runs XQL, which will send exactly "
        "the text shown here, without another review.")


def test_an_xsiam_query_with_no_xsiam_client_fails_as_not_configured_and_records_nothing(
        db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/encoded_powershell", json=XSIAM)
    defender = FakeHuntingClient(HuntingResult())
    registry = build_registry(sessionmaker(db_session.get_bind()), test_settings, hunting={"defender": defender})

    with pytest.raises(ToolError, match="Hunting is not configured for XSIAM here; nothing was sent"):
        _run(registry, "encoded_powershell")

    assert defender.calls == []
    assert db_session.scalars(select(HuntingQueryCall)).all() == []


def test_an_xsiam_query_is_recorded_not_sent_until_the_client_runs_xql(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/encoded_powershell", json=XSIAM)
    seen = []
    client = XsiamClient(url="https://api-acme.xdr.example", key_id="7", key="k",
                         http_client=httpx.Client(transport=httpx.MockTransport(seen.append)))
    registry = build_registry(sessionmaker(db_session.get_bind()), test_settings, hunting={"xsiam": client})

    with pytest.raises(ToolError, match="XQL hunting queries are not built yet; nothing was sent"):
        _run(registry, "encoded_powershell")

    assert seen == []
    db_session.expire_all()
    call = db_session.scalars(select(HuntingQueryCall)).one()
    assert (call.platform, call.kind, call.query_name, call.status) == (
        "xsiam", "hunting_query", "encoded_powershell", "not_sent")
