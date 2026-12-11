"""Scenario C, the agentic workbench MVP's acceptance run (docs/plans/agentic-workbench.md, increment 5), with a
scripted model and tests/fakes.py FakeHuntingClient: an alert's device is hunted by a saved Defender query a person
reviewed, an agent assesses the rows, and the run ends in a write-up when the risk is low or a person's decision when
it is elevated. Which path a real model takes is its judgement; these pin both.
"""

import pytest

from app import worker
from app.hunting.client import HuntingResult
from tests.fakes import FakeHuntingClient, ScriptedLLM
from tests.test_workflows_api import run_worker_once

HOST_PROCESSES = {
    "description": "Process starts on one device, newest first.",
    "platform": "defender",
    "query": "DeviceProcessEvents\n| where DeviceName =~ device\n| project Timestamp, DeviceName, FileName, ProcessCommandLine"
             "\n| order by Timestamp desc",
    "lookback_hours": 24,
    "input_schema": {"type": "object", "required": ["device"], "properties": {"device": {"type": "string", "maxLength": 100}}},
}
ROWS = HuntingResult(
    columns=[{"name": "Timestamp", "type": "datetime"}, {"name": "DeviceName", "type": "string"},
             {"name": "FileName", "type": "string"}, {"name": "ProcessCommandLine", "type": "string"}],
    rows=[{"Timestamp": "2026-12-01T11:00:00Z", "DeviceName": "ws-fin-07", "FileName": "powershell.exe",
           "ProcessCommandLine": "powershell -enc SQBFAFgA"},
          {"Timestamp": "2026-12-01T08:00:00Z", "DeviceName": "ws-fin-07", "FileName": "rundll32.exe",
           "ProcessCommandLine": "rundll32.exe C:\\Users\\Public\\x.dll,Start"}],
)
INVESTIGATE = {
    "name": "Investigate an endpoint alert",
    "instructions": "Read the alert and the device's process starts. Look up ATT&CK techniques if useful. Answer with "
                    "the risk (low or elevated), your confidence and what you found.",
    "model_tier": "strong",
    "input_schema": {"type": "object", "required": ["alert_title", "rows"],
                     "properties": {"alert_title": {"type": "string"}, "rows": {"type": "array", "items": {
                         # A skill takes closed objects only, so it names the columns the query projects.
                         "type": "object", "properties": {column: {"type": "string"} for column in
                                                          ("Timestamp", "DeviceName", "FileName", "ProcessCommandLine")}}}}},
    "output_schema": {"type": "object", "required": ["risk", "confidence", "findings"], "properties": {
        "risk": {"type": "string", "enum": ["low", "elevated"]},
        "confidence": {"type": "number"},
        "findings": {"type": "array", "items": {"type": "string"}}}},
    "allowed_tools": ["catalog_candidates"],
    "limits": {"max_output_tokens": 2000, "max_turns": 4, "max_step_tokens": 40000},
}
WRITE_UP = {
    "name": "Write up a low-risk finding",
    "instructions": "Write a short note saying why the alert needs no action.",
    "model_tier": "fast",
    "input_schema": {"type": "object", "required": ["findings"], "properties": {"findings": {"type": "array", "items": {"type": "string"}}}},
    "output_schema": {"type": "object", "required": ["summary"], "properties": {"summary": {"type": "string"}}},
}
WORKFLOW = {
    "name": "Endpoint investigation",
    "description": "Collects a device's process starts, has an agent assess them, and writes up a low risk or asks a "
                   "person about an elevated one.",
    "inputs": [{"name": "alert_title", "type": "string"}, {"name": "device_name", "type": "string"}],
    "limits": {"token_budget": 100000},
    "steps": [
        {"id": "collect", "type": "tool", "tool": "host_processes", "input": {"device": "$input.device_name"}},
        {"id": "assess", "type": "agent", "skill": "investigate-alert",
         "input": {"alert_title": "$input.alert_title", "rows": "$steps.collect.output.rows"}},
        {"id": "write_up", "type": "skill", "skill": "write-up", "when": {"value": "$steps.assess.output.risk", "in": ["low"]},
         "input": {"findings": "$steps.assess.output.findings"}},
        {"id": "review", "type": "tool", "tool": "request_review",
         "when": {"value": "$steps.assess.output.risk", "in": ["elevated"]},
         "input": {"title": "Elevated risk on an endpoint", "question": "Is the agent's finding right?",
                   "evidence": "$steps.assess.output"}},
    ],
}
INPUT = {"alert_title": "Suspicious PowerShell on ws-fin-07", "device_name": "ws-fin-07"}


@pytest.fixture
def scenario(db_client):
    """What a person does first: saves the hunting query in its editor, then the skills and the workflow."""
    for path, body in [("/api/hunting-queries/host_processes", HOST_PROCESSES), ("/api/skills/investigate-alert", INVESTIGATE),
                       ("/api/skills/write-up", WRITE_UP), ("/api/workflows/endpoint-investigation", WORKFLOW)]:
        saved = db_client.put(path, json=body)
        assert saved.status_code == 201, saved.json()


def _run(db_client, monkeypatch, test_settings, llm, hunting):
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: llm)
    monkeypatch.setattr(worker, "build_hunting_clients", lambda settings: hunting)
    queued = db_client.post("/api/workflows/endpoint-investigation/runs", json={"input": INPUT})
    assert queued.status_code == 202, queued.json()
    run_worker_once(monkeypatch, test_settings)
    run = db_client.get(f"/api/workflow-runs/{queued.json()['id']}").json()
    return run, {step["step_id"]: step for step in run["steps"]}


def _assessed(llm, risk):
    llm.queue_tool_turns([("catalog_candidates", {"techniques": ["T1059.001"]})],
                         {"risk": risk, "confidence": 0.8, "findings": ["Encoded PowerShell, then rundll32 from Public."]})


def test_an_elevated_risk_asks_a_person_who_decides_on_the_run(db_client, monkeypatch, test_settings, scenario):
    llm, client = ScriptedLLM(), FakeHuntingClient(ROWS)
    _assessed(llm, "elevated")

    run, steps = _run(db_client, monkeypatch, test_settings, llm, {"defender": client})

    assert (run["status"], run["error"]) == ("succeeded", None)
    assert {step: steps[step]["status"] for step in steps} == {
        "collect": "succeeded", "assess": "succeeded", "write_up": "skipped", "review": "succeeded"}
    # The device reached the tenant only as a `let` literal ahead of the reviewed text.
    (call,) = client.calls
    assert call["query"].startswith('let device = @"ws-fin-07";\n' + HOST_PROCESSES["query"])
    assert steps["collect"]["output"]["inputs"] == {"device": "ws-fin-07"}
    # The agent read the rows it was given and called a local read tool; nothing it did reached the tenant.
    assert [(c["tool"], c["status"]) for c in steps["assess"]["trace"]["calls"]] == [("catalog_candidates", "ok")]
    assert "rundll32.exe" in llm.calls[0]["user"] and llm.calls[0]["tools"] == ["catalog_candidates"]
    skipped = db_client.get(f"/api/workflow-runs/{run['id']}/steps/write_up/input").json()
    assert (skipped["input"], skipped["when"]["compared"]) == (None, "elevated")  # the value its condition compared
    assert run["decision"] == {"status": "waiting", "count": 1, "waiting": 1, "decided_by": None, "decided_at": None}

    (request,) = db_client.get(f"/api/review-requests?run_id={run['id']}").json()
    assert (request["title"], request["evidence"]["risk"]) == ("Elevated risk on an endpoint", "elevated")
    decided = db_client.post(f"/api/review-requests/{request['id']}/decision",
                             json={"decision": "approved", "note": "Isolate the host."})
    assert decided.status_code == 200, decided.json()
    shown = db_client.get(f"/api/workflow-runs/{run['id']}").json()["decision"]
    assert (shown["status"], shown["decided_by"], shown["waiting"]) == ("approved", "local", 0)
    assert shown["decided_at"] is not None


def test_a_low_risk_ends_in_a_write_up_and_asks_nobody(db_client, monkeypatch, test_settings, scenario):
    llm = ScriptedLLM()
    _assessed(llm, "low")
    llm.queue("WriteUpOutput", {"summary": "A signed admin script; no action needed."})

    run, steps = _run(db_client, monkeypatch, test_settings, llm, {"defender": FakeHuntingClient(ROWS)})

    assert (run["status"], run["decision"]) == ("succeeded", None)
    assert {step: steps[step]["status"] for step in steps} == {
        "collect": "succeeded", "assess": "succeeded", "write_up": "succeeded", "review": "skipped"}
    assert steps["write_up"]["output"] == {"summary": "A signed admin script; no action needed."}
    assert db_client.get(f"/api/review-requests?run_id={run['id']}").json() == []


def test_without_hunting_configured_the_collect_step_fails_and_nothing_after_it_starts(db_client, monkeypatch,
                                                                                         test_settings, scenario):
    llm = ScriptedLLM()

    run, steps = _run(db_client, monkeypatch, test_settings, llm, {})

    assert run["status"] == "failed"
    assert list(steps) == ["collect"]
    assert steps["collect"]["status"] == "failed"
    assert "Hunting is not configured" in steps["collect"]["error"]
    assert llm.calls == []

