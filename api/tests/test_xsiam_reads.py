"""Reading Cortex XSIAM alerts and correlation rules (assistant authoring increments 7.5.4 and 7.5.5): the XSIAM
client's signed requests, its factory settings, the fake security API's answers and the `xsiam_alerts` and
`xsiam_detection_rules` tools. Nothing here reaches the network: the client
talks to an httpx.MockTransport or to the fake API in process."""

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app import worker
from app.hunting.client import HuntingError, Page
from app.hunting.factory import HuntingNotConfigured, build_hunting_clients
from app.hunting.xsiam import XsiamClient
from app.models import HuntingQueryCall
from app.workflows import build_registry
from stand_ins import security_api
from stand_ins.security_api import app as fake_security_api
from tests.fakes import FakeHuntingClient
from tests.test_hunting_platform import CONFIGURED as DEFENDER
from tests.test_workflows_api import run_worker_once
from workflow_engine import ToolContext, ToolError

KEY = "xsiam-key-value"
NOW = datetime(2026, 12, 6, 9, 30, tzinfo=UTC)
WALL = NOW.timestamp() + 0.75  # the client signs with whole seconds
CONFIGURED = {"hunting_xsiam_url": "https://api-acme.xdr.eu.paloaltonetworks.com", "hunting_xsiam_api_key_id": "7",
              "hunting_xsiam_api_key": SecretStr(KEY)}


def _reply(*alerts: dict, total: int | None = None) -> httpx.Response:
    count = len(alerts) if total is None else total
    return httpx.Response(200, json={"reply": {"total_count": count, "result_count": len(alerts),
                                               "alerts": list(alerts)}})


def _client(*responses: httpx.Response) -> tuple[XsiamClient, list[httpx.Request]]:
    seen, answers = [], iter(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return next(answers, _reply())

    client = XsiamClient(url="https://api-acme.xdr.example", key_id="7", key=KEY,
                         http_client=httpx.Client(transport=httpx.MockTransport(handler)), wall=lambda: WALL)
    return client, seen


def _read(client, **kwargs):
    return client.list_alerts(**({"created_after": NOW - timedelta(hours=24), "top": 50, "timeout_seconds": 30}
                                 | kwargs))


def test_an_alert_read_is_one_post_signed_with_the_advanced_key():
    client, seen = _client()

    _read(client, severities=["critical", "low", "low"])
    _read(client)

    first, second = seen
    assert (first.method, str(first.url)) == (
        "POST", "https://api-acme.xdr.example/public_api/v2/alerts/get_alerts_multi_events")
    nonce, timestamp = first.headers["x-xdr-nonce"], first.headers["x-xdr-timestamp"]
    assert re.fullmatch(r"[A-Za-z0-9]{64}", nonce) and timestamp == str(int(NOW.timestamp()) * 1000)
    assert first.headers["x-xdr-auth-id"] == "7"
    assert first.headers["Authorization"] == hashlib.sha256(f"{KEY}{nonce}{timestamp}".encode()).hexdigest()
    assert KEY not in str(first.headers) + first.content.decode()
    assert second.headers["x-xdr-nonce"] != nonce  # a new nonce each request
    assert json.loads(first.content) == {"request_data": {
        "filters": [{"field": "creation_time", "operator": "gte", "value": int(NOW.timestamp() * 1000) - 86_400_000},
                    {"field": "severity", "operator": "in", "value": ["low", "critical"]}],
        "search_from": 0, "search_to": 50, "sort": {"field": "creation_time", "keyword": "desc"}}}
    assert len(json.loads(second.content)["request_data"]["filters"]) == 1


def test_alerts_come_back_newest_first_and_more_is_said_from_the_total():
    client, _ = _client(_reply({"alert_id": "a", "detection_timestamp": 1}, {"alert_id": "b"},
                               {"alert_id": "c", "detection_timestamp": 3}, total=9),
                        _reply({"alert_id": "a", "detection_timestamp": 1}))

    page = _read(client, top=3)
    exact = _read(client, top=3)

    assert ([item["alert_id"] for item in page.items], page.more) == (["c", "a", "b"], True)
    assert (len(exact.items), exact.more) == (1, False)


def test_more_alerts_than_asked_for_are_cut_and_odd_times_sort_last():
    client, _ = _client(httpx.Response(200, content=(
        b'{"reply": {"alerts": [{"alert_id": "huge", "detection_timestamp": 1' + b"0" * 400 + b'}, '
        b'{"alert_id": "nan", "detection_timestamp": NaN}, {"alert_id": "new", "detection_timestamp": 5}, '
        b'{"alert_id": "old", "detection_timestamp": 2}]}}')))

    page = _read(client, top=3)

    assert ([item["alert_id"] for item in page.items[:2]], len(page.items), page.more) == (["new", "old"], 3, True)


@pytest.mark.parametrize(("response", "message"), [
    (httpx.Response(401, json={"reply": {"err_code": 401, "err_msg": "Public API request unauthorized"}}),
     "XSIAM refused the API key (HTTP 401): 401: Public API request unauthorized; check HUNTING_XSIAM_API_KEY_ID and "
     "HUNTING_XSIAM_API_KEY (an advanced key), and that this machine's clock is right."),
    (httpx.Response(403, json={}), "XSIAM refused the API key's access (HTTP 403): its role needs to read alerts."),
    (httpx.Response(402, json={}), "XSIAM refused the call: the tenant's licence doesn't cover it (HTTP 402)."),
    (httpx.Response(429), "XSIAM is throttling alert reads (HTTP 429); try again later."),
    (httpx.Response(429, headers={"Retry-After": "20"}), "XSIAM is throttling alert reads (HTTP 429); try again in 20 s."),
    (httpx.Response(500, json={"reply": {"err_code": 500, "err_msg": "bad filter", "err_extra": "x"}}),
     "XSIAM refused the alert read (HTTP 500): 500: bad filter."),
    (httpx.Response(302, headers={"Location": "https://elsewhere.example/"}),
     "XSIAM answered with a redirect (HTTP 302), which is not followed."),
    (httpx.Response(200, text="<html>"), "XSIAM answered with something other than a JSON object."),
    (httpx.Response(200, json={"reply": {"alerts": "none"}}), "XSIAM answered without a list of alerts."),
])
def test_a_failed_alert_read_is_a_hunting_error_without_the_key(response, message):
    client, _ = _client(response)

    with pytest.raises(HuntingError) as raised:
        _read(client)

    assert str(raised.value) == message
    assert KEY not in str(raised.value)


@pytest.mark.parametrize("arguments", [{"statuses": ["new"]}, {"severities": ["urgent"]}, {"top": 101}, {"top": 0},
                                       {"created_after": datetime(2026, 12, 5)}])
def test_a_value_the_client_does_not_know_is_never_sent(arguments):
    client, seen = _client()

    with pytest.raises(ValueError):
        _read(client, **arguments)

    assert seen == []


def test_hunting_queries_are_not_sent_to_xsiam_yet():
    client, seen = _client()

    with pytest.raises(HuntingError, match="not built yet") as raised:
        client.run("dataset = xdr_data", lookback_hours=1, timeout_seconds=30)
    assert (raised.value.sent, seen) == (False, [])


def test_the_factory_builds_both_platforms_when_both_are_configured(test_settings):
    assert set(build_hunting_clients(test_settings.model_copy(update={**DEFENDER, **CONFIGURED}))) == {
        "defender", "xsiam"}


def test_the_factory_builds_xsiam_only_when_fully_configured(test_settings):
    clients = build_hunting_clients(test_settings.model_copy(update=CONFIGURED))
    assert set(clients) == {"xsiam"} and isinstance(clients["xsiam"], XsiamClient)
    local = build_hunting_clients(test_settings.model_copy(update={**CONFIGURED,
                                                                   "hunting_xsiam_url": "http://security-api:8100"}))
    assert set(local) == {"xsiam"}


@pytest.mark.parametrize(("update", "message"), [
    ({"hunting_xsiam_api_key": None}, "XSIAM hunting is half configured: set HUNTING_XSIAM_API_KEY too"),
    ({"hunting_xsiam_url": None}, "set HUNTING_XSIAM_URL too"),
    ({"hunting_xsiam_api_key_id": "7\r\nX-Evil: 1"}, "HUNTING_XSIAM_API_KEY_ID must be the API key's id"),
    ({"hunting_xsiam_url": "http://api-acme.example.com"}, "HUNTING_XSIAM_URL must use https"),
    ({"hunting_xsiam_url": "https://api-acme.example.com/public_api"}, "HUNTING_XSIAM_URL must be an origin"),
])
def test_the_factory_refuses_a_half_or_unsafe_xsiam_configuration(test_settings, update, message):
    with pytest.raises(HuntingNotConfigured, match=message) as raised:
        build_hunting_clients(test_settings.model_copy(update={**CONFIGURED, **update}))
    assert KEY not in str(raised.value)


def test_the_worker_will_not_start_with_xsiam_half_configured(monkeypatch, capsys):
    monkeypatch.setenv("LLM_PROVIDER", "offline")
    monkeypatch.setenv("HUNTING_XSIAM_URL", "https://api-acme.example.com")
    monkeypatch.chdir("tests")  # no api/.env here

    assert worker.main(["--once"]) == 2
    assert "XSIAM hunting is half configured: set HUNTING_XSIAM_API_KEY_ID, HUNTING_XSIAM_API_KEY too" \
           in capsys.readouterr().err


# The fake security API, with its alert clock pinned. Counted by hand from stand_ins/xsiam_data.py: created 3, 6,
# 15, 22, 40 and 100 hours before the clock; x1001 high, x1002 medium, x1003 low, x1004 critical, x1005
# informational, x1006 high.

def _fake(monkeypatch, key=security_api.XSIAM_KEY, wall=None) -> XsiamClient:
    monkeypatch.setattr(security_api, "alerts_clock", lambda: NOW)
    monkeypatch.setattr(security_api, "wall_clock", lambda: NOW.timestamp())
    return XsiamClient(url="http://security-api:8100", key_id=security_api.XSIAM_KEY_ID, key=key,
                       http_client=TestClient(fake_security_api), wall=wall or (lambda: NOW.timestamp()))


@pytest.mark.parametrize(("hours", "severities", "top", "ids", "more"), [
    (24, [], 50, ["x1001", "x1002", "x1003", "x1004"], False),
    (24, ["high", "critical"], 50, ["x1001", "x1004"], False),
    (200, ["high"], 50, ["x1001", "x1006"], False),
    (200, [], 2, ["x1001", "x1002"], True),
    (2, [], 50, [], False),
])
def test_the_fake_answers_an_xsiam_read_as_counted_by_hand(monkeypatch, hours, severities, top, ids, more):
    page = _read(_fake(monkeypatch), created_after=NOW - timedelta(hours=hours), severities=severities, top=top)

    assert ([item["alert_id"] for item in page.items], page.more) == (ids, more)


def test_the_fake_refuses_a_wrong_key_and_a_stale_timestamp(monkeypatch):
    with pytest.raises(HuntingError, match="refused the API key .HTTP 401."):
        _read(_fake(monkeypatch, key="wrong"))
    with pytest.raises(HuntingError, match="refused the API key .HTTP 401."):
        _read(_fake(monkeypatch, wall=lambda: NOW.timestamp() - 600))


def test_the_fake_refuses_a_body_it_does_not_understand(monkeypatch):
    client = _fake(monkeypatch)
    headers = client._headers()

    odd = TestClient(fake_security_api).post("/public_api/v2/alerts/get_alerts_multi_events", headers=headers, json={
        "request_data": {"filters": [], "search_from": 0, "search_to": 5,
                         "sort": {"field": "creation_time", "keyword": "desc"}}})

    assert odd.status_code == 400


# The xsiam_alerts tool

WORKFLOW = {"name": "XSIAM alerts", "inputs": [], "limits": {"token_budget": 1000},
            "steps": [{"id": "alerts", "type": "tool", "tool": "xsiam_alerts",
                       "input": {"lookback_hours": 24, "severity": ["high", "critical"], "limit": 20}}]}


def test_a_workflow_reads_xsiam_alerts_from_the_fake_through_the_worker_and_the_call_is_recorded(
        db_client, db_session, monkeypatch, test_settings):
    assert db_client.put("/api/workflows/xsiam-alerts", json=WORKFLOW).status_code == 201
    queued = db_client.post("/api/workflows/xsiam-alerts/runs", json={"input": {}})
    fake = XsiamClient(url="http://security-api:8100", key_id=security_api.XSIAM_KEY_ID, key=security_api.XSIAM_KEY,
                       http_client=TestClient(fake_security_api))
    monkeypatch.setattr(worker, "build_hunting_clients", lambda settings: {"xsiam": fake})

    run_worker_once(monkeypatch, test_settings)  # the tool, the key's timestamp and the fake use the wall clock

    run = db_client.get(f"/api/workflow-runs/{queued.json()['id']}").json()
    assert (run["status"], run["error"]) == ("succeeded", None)
    output = run["steps"][0]["output"]
    assert [(alert["id"], alert["severity"], alert["status"], alert["case_id"]) for alert in output["alerts"]] == [
        ("x1001", "high", "STATUS_010_NEW", "2001"), ("x1004", "critical", "STATUS_010_NEW", "2003")]
    assert output["alerts"][0]["mitre_techniques"] == ["T1003.001"]
    assert (output["platform"], output["alert_count"], output["truncated"], output["untrusted"]) == (
        "xsiam", 2, False, True)
    assert "user1" not in str(output)  # an alert's user is left out
    call = db_session.scalars(select(HuntingQueryCall)).one()
    assert (call.platform, call.kind, call.query_name, call.query_version, call.request, call.status,
            call.row_count) == ("xsiam", "alerts", "xsiam_alerts", None,
                                {"lookback_hours": 24, "severity": ["high", "critical"], "limit": 20}, "succeeded", 2)


def test_the_api_lists_the_xsiam_tool_but_cannot_read_alerts(db_client, db_session):
    tools = {tool["name"]: tool for tool in db_client.get("/api/tools").json()}
    assert tools["xsiam_alerts"]["for_agents"] is False

    tool = db_client.app.state.workflow_registry.get("xsiam_alerts")
    with pytest.raises(ToolError, match="Reading alerts is not configured for XSIAM here; nothing was sent"):
        tool.run(tool.input_model(), ToolContext(run_id=7, step_id="alerts"))
    assert db_session.scalars(select(HuntingQueryCall)).all() == []


def test_xsiam_alerts_are_cleaned_and_their_techniques_read(db_session, test_settings):
    client = FakeHuntingClient(Page(items=[
        {"alert_id": 42, "name": "Odd‮ name", "case_id": 9, "detection_timestamp": 1_796_000_000_000,
         "mitre_technique_id_and_name": ["T1059.001 - PowerShell", "not a technique", 5, "T1486", "T١٠٠٣"],
         "user_name": "corp/someone", "description": {"nested": True}},
        {"detection_timestamp": "yesterday"}]))
    settings = test_settings.model_copy(update={"hunting_max_rows": 10})
    tool = build_registry(sessionmaker(db_session.get_bind()), settings, hunting={"xsiam": client}).get("xsiam_alerts")

    output = tool.run(tool.input_model(limit=100), ToolContext(run_id=7, step_id="alerts")).model_dump()

    first, second = output["alerts"]
    assert (first["id"], first["name"], first["case_id"], first["description"]) == ("42", "Odd name", "9", None)
    assert (first["mitre_techniques"], first["detected_at"]) == (["T1059.001", "T1486"], "2026-11-30T00:53:20Z")
    assert (second["id"], second["detected_at"]) == ("", None)
    assert "someone" not in str(output)
    assert (client.calls[0]["top"], client.calls[0]["statuses"]) == (10, [])


def test_a_worker_with_only_defender_cannot_read_xsiam_alerts(db_session, test_settings):
    tool = build_registry(sessionmaker(db_session.get_bind()), test_settings,
                          hunting={"defender": FakeHuntingClient(Page())}).get("xsiam_alerts")

    with pytest.raises(ToolError, match="Reading alerts is not configured for XSIAM here"):
        tool.run(tool.input_model(), ToolContext(run_id=7, step_id="alerts"))


def test_the_xsiam_read_follows_the_lookback_cap_and_the_days_calls(db_session, test_settings):
    client = FakeHuntingClient(Page())
    settings = test_settings.model_copy(update={"hunting_max_lookback_hours": 48, "hunting_max_calls_per_day": 0})
    tool = build_registry(sessionmaker(db_session.get_bind()), settings, hunting={"xsiam": client}).get("xsiam_alerts")

    with pytest.raises(ToolError, match=r"lookback_hours: at most 48 hours here"):
        tool.run(tool.input_model(lookback_hours=49), ToolContext(run_id=7, step_id="alerts"))
    assert db_session.scalars(select(HuntingQueryCall)).all() == []
    with pytest.raises(ToolError, match=r"turned off on this platform \(HUNTING_MAX_CALLS_PER_DAY=0\)"):
        tool.run(tool.input_model(), ToolContext(run_id=7, step_id="alerts"))

    assert client.calls == []
    db_session.expire_all()
    call = db_session.scalars(select(HuntingQueryCall)).one()
    assert (call.platform, call.kind, call.status) == ("xsiam", "alerts", "refused")


# Correlation rules: the client, the fake and the xsiam_detection_rules tool. Counted by hand from
# stand_ins/xsiam_rules.py: rules 3001 to 3004 in that order; 3002 disabled; 3003 raises alert x1006.

def _rules_reply(*rules: dict, total: int | None = None) -> httpx.Response:
    """Top-level, as the XSOAR integration's tests mock correlations/get."""
    return httpx.Response(200, json={"objects_count": len(rules) if total is None else total, "objects": list(rules)})


def test_a_rule_read_is_one_signed_post_with_no_filter_for_one_more_than_asked():
    client, seen = _client(_rules_reply({"rule_id": 1}), _rules_reply())

    page = client.list_detection_rules(top=40, timeout_seconds=30)
    client.list_detection_rules(top=100, timeout_seconds=30)

    request, at_most = seen
    assert (request.method, str(request.url)) == ("POST", "https://api-acme.xdr.example/public_api/v1/correlations/get")
    nonce, timestamp = request.headers["x-xdr-nonce"], request.headers["x-xdr-timestamp"]
    assert request.headers["Authorization"] == hashlib.sha256(f"{KEY}{nonce}{timestamp}".encode()).hexdigest()
    assert json.loads(request.content) == {"request_data": {"filters": [], "search_from": 0, "search_to": 41,
                                                            "extended_view": False}}
    assert json.loads(at_most.content)["request_data"]["search_to"] == 100  # the page's limit
    assert (page.items, page.more) == ([{"rule_id": 1}], False)


def test_rules_are_read_at_the_top_level_or_under_reply():
    rules = [{"rule_id": 1}, {"rule_id": 2}]
    client, _ = _client(_rules_reply(*rules, total=5),
                        httpx.Response(200, json={"reply": {"objects_count": 5, "objects": rules}}))

    top_level = client.list_detection_rules(top=10, timeout_seconds=30)
    wrapped = client.list_detection_rules(top=10, timeout_seconds=30)

    assert top_level == wrapped == Page(items=rules, more=True)


def test_rules_keep_xsiams_order_and_more_is_said_from_the_count():
    client, _ = _client(_rules_reply({"rule_id": 2}, {"rule_id": 1}, total=7),
                        _rules_reply({"rule_id": 2}, {"rule_id": 1}, {"rule_id": 3}, total=2),
                        _rules_reply({"rule_id": 2}, total=True))

    counted = client.list_detection_rules(top=2, timeout_seconds=30)
    longer = client.list_detection_rules(top=2, timeout_seconds=30)
    odd_count = client.list_detection_rules(top=2, timeout_seconds=30)

    assert ([item["rule_id"] for item in counted.items], counted.more) == ([2, 1], True)
    assert ([item["rule_id"] for item in longer.items], longer.more) == ([2, 1], True)
    assert (len(odd_count.items), odd_count.more) == (1, False)


@pytest.mark.parametrize("top", [0, 101])
def test_a_rule_read_outside_the_page_size_is_never_sent(top):
    client, seen = _client()

    with pytest.raises(ValueError):
        client.list_detection_rules(top=top, timeout_seconds=30)
    assert seen == []


@pytest.mark.parametrize(("response", "message"), [
    (httpx.Response(403, json={}), "XSIAM refused the API key's access (HTTP 403): its role needs to read correlation "
                                   "rules."),
    (httpx.Response(429), "XSIAM is throttling correlation rule reads (HTTP 429); try again later."),
    (httpx.Response(500, json={"reply": {"err_code": 500, "err_msg": "bad"}}),
     "XSIAM refused the correlation rule read (HTTP 500): 500: bad."),
    (httpx.Response(200, json={"reply": {"objects": [1]}}), "XSIAM answered without a list of correlation rules."),
    (httpx.Response(200, json={"reply": {"err_code": None}}), "XSIAM answered without a list of correlation rules."),
])
def test_a_failed_rule_read_says_what_was_read(response, message):
    client, _ = _client(response)

    with pytest.raises(HuntingError) as raised:
        client.list_detection_rules(top=10, timeout_seconds=30)
    assert str(raised.value) == message


@pytest.mark.parametrize(("top", "ids", "more"), [(50, [3001, 3002, 3003, 3004], False), (2, [3001, 3002], True)])
def test_the_fake_answers_a_rule_read_as_counted_by_hand(monkeypatch, top, ids, more):
    page = _fake(monkeypatch).list_detection_rules(top=top, timeout_seconds=30)

    assert ([item["rule_id"] for item in page.items], page.more) == (ids, more)


def test_the_fake_refuses_a_rule_read_it_does_not_understand_or_did_not_sign(monkeypatch):
    client = _fake(monkeypatch)
    fake = TestClient(fake_security_api)

    filtered = fake.post("/public_api/v1/correlations/get", headers=client._headers(), json={"request_data": {
        "filters": [{"field": "name", "operator": "EQ", "value": "x"}], "search_from": 0, "search_to": 5,
        "extended_view": False}})
    with pytest.raises(HuntingError, match="refused the API key .HTTP 401."):
        _fake(monkeypatch, key="wrong").list_detection_rules(top=5, timeout_seconds=30)

    assert filtered.status_code == 400


RULES_WORKFLOW = {"name": "XSIAM rules", "inputs": [], "limits": {"token_budget": 1000},
                  "steps": [{"id": "rules", "type": "tool", "tool": "xsiam_detection_rules", "input": {"limit": 3}}]}


def test_a_workflow_reads_xsiam_rules_from_the_fake_through_the_worker_and_the_call_is_recorded(
        db_client, db_session, monkeypatch, test_settings):
    assert db_client.put("/api/workflows/xsiam-rules", json=RULES_WORKFLOW).status_code == 201
    queued = db_client.post("/api/workflows/xsiam-rules/runs", json={"input": {}})
    fake = XsiamClient(url="http://security-api:8100", key_id=security_api.XSIAM_KEY_ID, key=security_api.XSIAM_KEY,
                       http_client=TestClient(fake_security_api))
    monkeypatch.setattr(worker, "build_hunting_clients", lambda settings: {"xsiam": fake})

    run_worker_once(monkeypatch, test_settings)

    run = db_client.get(f"/api/workflow-runs/{queued.json()['id']}").json()
    assert (run["status"], run["error"]) == ("succeeded", None)
    output = run["steps"][0]["output"]
    assert [(rule["id"], rule["enabled"], rule["severity"]) for rule in output["rules"]] == [
        ("3001", True, "SEV_030_MEDIUM"), ("3002", False, "SEV_020_LOW"), ("3003", True, "SEV_040_HIGH")]
    archive, logons = output["rules"][1], output["rules"][2]
    assert (archive["tactics"], archive["mitre_techniques"]) == (["TA0009", "TA0010"], ["T1560.001", "T1048"])
    assert (logons["alert_name"], logons["schedule"], logons["search_window"], logons["execution_mode"],
            logons["action"]) == ("Many failed logons, then a success", "10 minutes", "30 minutes", "SCHEDULED",
                                  "ALERTS")
    assert logons["query"].startswith("dataset = xdr_data\n| filter event_type = ENUM.EVENT_LOG")
    assert (output["platform"], output["rule_count"], output["truncated"], output["untrusted"]) == (
        "xsiam", 3, True, True)
    assert "agent_hostname\"" not in str(output) and "alert_fields" not in str(output)  # mappings are left out
    call = db_session.scalars(select(HuntingQueryCall)).one()
    assert (call.platform, call.kind, call.query_name, call.query_version, call.request, call.status,
            call.row_count) == ("xsiam", "detection_rules", "xsiam_detection_rules", None, {"limit": 3},
                                "succeeded", 3)


def test_the_api_lists_the_xsiam_rules_tool_but_cannot_read_rules(db_client, db_session):
    tools = {tool["name"]: tool for tool in db_client.get("/api/tools").json()}
    assert tools["xsiam_detection_rules"]["for_agents"] is False

    tool = db_client.app.state.workflow_registry.get("xsiam_detection_rules")
    with pytest.raises(ToolError, match="Reading detection rules is not configured for XSIAM here; nothing was sent"):
        tool.run(tool.input_model(), ToolContext(run_id=7, step_id="rules"))
    assert db_session.scalars(select(HuntingQueryCall)).all() == []


def test_xsiam_rules_are_cleaned_and_odd_shapes_read_as_nothing(db_session, test_settings):
    long_query = "dataset = xdr_data\n" + "x" * 10_000
    client = FakeHuntingClient(Page(items=[
        {"rule_id": 9, "name": "Odd\u202e name", "is_enabled": "yes", "xql_query": long_query,
         "mitre_defs": {"TA0002 - Execution": ["T1059.001 - PowerShell", "T1059.001 - PowerShell", 5, "nonsense"],
                        "not a tactic": ["T1486 - Data Encrypted for Impact"], "TA0040 - Impact": "T1490"},
         "alert_fields": {"user": "corp/someone"}},
        {"mitre_defs": ["TA0001"], "xql_query": {"not": "text"}, "is_enabled": False}]))
    settings = test_settings.model_copy(update={"hunting_max_rows": 10})
    tool = build_registry(sessionmaker(db_session.get_bind()), settings,
                          hunting={"xsiam": client}).get("xsiam_detection_rules")

    output = tool.run(tool.input_model(), ToolContext(run_id=7, step_id="rules")).model_dump()

    first, second = output["rules"]
    assert (first["id"], first["name"], first["enabled"]) == ("9", "Odd name", None)
    assert (first["tactics"], first["mitre_techniques"]) == (["TA0002", "TA0040"], ["T1059.001", "T1486"])
    assert (len(first["query"]), first["query_truncated"]) == (10_000, True)
    assert (second["id"], second["enabled"], second["tactics"], second["query"], second["query_truncated"]) == (
        "", False, [], "", False)
    assert "someone" not in str(output)
    assert client.calls == [{"rules_top": 10, "timeout_seconds": settings.hunting_timeout_seconds}]


def test_a_technique_repeated_under_several_tactics_leaves_room_for_the_rest(db_session, test_settings):
    client = FakeHuntingClient(Page(items=[{"rule_id": 1, "mitre_defs": {
        "TA0001 - Initial Access": ["T1078 - Valid Accounts"] * 30,
        "TA0003 - Persistence": ["T1078 - Valid Accounts"] * 30,
        "TA0040 - Impact": ["T1486 - Data Encrypted for Impact"]}}]))
    tool = build_registry(sessionmaker(db_session.get_bind()), test_settings,
                          hunting={"xsiam": client}).get("xsiam_detection_rules")

    (rule,) = tool.run(tool.input_model(), ToolContext(run_id=7, step_id="rules")).model_dump()["rules"]

    assert rule["mitre_techniques"] == ["T1078", "T1486"]
