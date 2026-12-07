"""The Defender XDR client (app/hunting/defender.py), its factory, the fake security API (stand_ins/) and the record
and daily cap of calls (app/hunting/calls.py). Nothing here reaches the network: the client talks to an
httpx.MockTransport or to the fake API in process."""

import gzip
import json
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import worker
from app.config import Settings
from app.hunting import transport
from app.hunting.client import HuntingError, HuntingResult
from app.hunting.defender import DefenderClient
from app.hunting.factory import HuntingNotConfigured, build_hunting_clients
from app.models import HuntingQueryCall
from stand_ins import security_api
from stand_ins.security_api import app as fake_security_api
from tests.fakes import FakeHuntingClient
from workflow_engine import ToolError
from tests.test_hunting_queries import ALERTS, COUNTS, WORKFLOW, _registry, _run
from tests.test_workflows_api import run_worker_once

SECRET = "s3cret-value"
CONFIGURED = {"hunting_defender_tenant_id": "contoso.onmicrosoft.com", "hunting_defender_client_id": "app-id",
              "hunting_defender_client_secret": SecretStr(SECRET)}
GRAPH = {"schema": [{"name": "Severity", "type": "String"}, {"name": "Alerts", "type": "Int64"}],
         "results": [{"Severity": "High", "Alerts": 3}]}


@pytest.fixture(autouse=True)
def _canned_fake(monkeypatch):
    """These tests expect the fake's canned answers, even in a shell where FAKE_SECURITY_KUSTO_URL is set."""
    monkeypatch.setattr(security_api, "KUSTO_URL", "")


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _client(handler, clock=None) -> DefenderClient:
    return DefenderClient(tenant_id="tenant-1", client_id="app-id", client_secret=SECRET,
                          graph_url="https://graph.example", login_url="https://login.example",
                          http_client=httpx.Client(transport=httpx.MockTransport(handler)), clock=clock or Clock())


def _platform(token_responses=None, query_responses=None):
    """A handler answering sign-ins and queries in turn, and the requests it saw."""
    seen = []
    tokens = iter(token_responses or [])
    queries = iter(query_responses or [])

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/oauth2/v2.0/token"):
            return next(tokens, httpx.Response(200, json={"access_token": f"token-{len(seen)}", "expires_in": 3600}))
        return next(queries, httpx.Response(200, json=GRAPH))

    return handler, seen


def test_the_client_signs_in_with_client_credentials_and_sends_the_query_with_its_timespan():
    handler, seen = _platform()

    result = _client(handler).run("AlertInfo\n| take 201", lookback_hours=24, timeout_seconds=30)

    assert result == HuntingResult(columns=GRAPH["schema"], rows=GRAPH["results"])
    sign_in, query = seen
    assert str(sign_in.url) == "https://login.example/tenant-1/oauth2/v2.0/token"
    assert parse_qs(sign_in.content.decode()) == {
        "grant_type": ["client_credentials"], "client_id": ["app-id"], "client_secret": [SECRET],
        "scope": ["https://graph.example/.default"]}
    assert (query.method, str(query.url)) == ("POST", "https://graph.example/v1.0/security/runHuntingQuery")
    assert query.headers["Authorization"] == "Bearer token-1"
    assert json.loads(query.content) == {"Query": "AlertInfo\n| take 201", "Timespan": "PT24H"}


def test_a_token_is_reused_until_shortly_before_it_expires_and_dropped_when_refused():
    handler, seen = _platform(query_responses=[
        httpx.Response(200, json=GRAPH), httpx.Response(200, json=GRAPH), httpx.Response(200, json=GRAPH),
        httpx.Response(401, json={"error": {"code": "InvalidAuthenticationToken", "message": "expired"}})])
    clock = Clock()
    client = _client(handler, clock)

    client.run("AlertInfo", lookback_hours=1, timeout_seconds=30)
    clock.now += 3600 - 121
    client.run("AlertInfo", lookback_hours=1, timeout_seconds=30)
    clock.now += 2
    client.run("AlertInfo", lookback_hours=1, timeout_seconds=30)  # within two minutes of expiry: signs in again
    with pytest.raises(HuntingError, match="HTTP 401"):
        client.run("AlertInfo", lookback_hours=1, timeout_seconds=30)
    client.run("AlertInfo", lookback_hours=1, timeout_seconds=30)  # the refused token is not used again

    paths = ["token" if request.url.path.endswith("/token") else "query" for request in seen]
    assert paths == ["token", "query", "query", "token", "query", "query", "token", "query"]


@pytest.mark.parametrize(("response", "message"), [
    (httpx.Response(429, headers={"Retry-After": "30"}, json={"error": {"code": "TooManyRequests"}}),
     "Defender XDR is throttling hunting queries (HTTP 429); try again in 30 s."),
    (httpx.Response(400, json={"error": {"code": "BadRequest", "message": "Query could not be parsed at 'x'"}}),
     "Defender XDR refused the query (HTTP 400): BadRequest: Query could not be parsed at 'x'."),
    (httpx.Response(403, json={"error": {"code": "Forbidden", "message": "Missing role"}}),
     "Defender XDR refused the app's access (HTTP 403): the app registration needs the ThreatHunting.Read.All "
     "application permission, with admin consent."),
    (httpx.Response(302, headers={"Location": "https://elsewhere.example/"}),
     "Defender XDR answered with a redirect (HTTP 302), which is not followed."),
    (httpx.Response(503, text="<html>down</html>"), "Defender XDR answered HTTP 503."),
    (httpx.Response(200, text="not json"), "Defender XDR answered with something other than a JSON object."),
    (httpx.Response(200, json={"results": []}), "Defender XDR answered without a schema and results."),
    (httpx.Response(200, json={"schema": [], "results": [["a"]]}),
     "Defender XDR answered with a column or row that is not an object."),
])
def test_a_platform_failure_is_a_hunting_error_the_step_can_show(response, message):
    handler, seen = _platform(query_responses=[response])

    with pytest.raises(HuntingError) as raised:
        _client(handler).run("AlertInfo", lookback_hours=1, timeout_seconds=30)

    assert str(raised.value) == message
    assert len(seen) == 2  # a redirect is not followed


def test_a_failed_sign_in_names_the_settings_and_entras_codes_but_never_the_secret():
    handler, seen = _platform(token_responses=[httpx.Response(401, json={
        "error": "invalid_client", "error_codes": [7000215],
        "error_description": f"AADSTS7000215: Invalid client secret provided: {SECRET}"})])

    with pytest.raises(HuntingError) as raised:
        _client(handler).run("AlertInfo", lookback_hours=1, timeout_seconds=30)

    assert str(raised.value) == (
        "Signing in to Defender XDR failed (HTTP 401, invalid_client, AADSTS7000215); check "
        "HUNTING_DEFENDER_TENANT_ID, HUNTING_DEFENDER_CLIENT_ID and HUNTING_DEFENDER_CLIENT_SECRET. Nothing was sent.")
    assert SECRET not in str(raised.value)
    assert len(seen) == 1


@pytest.mark.parametrize(("error", "message"), [
    (httpx.ReadTimeout("slow"), "Defender XDR did not answer in time."),
    (httpx.ConnectError("refused"), "Could not reach Defender XDR (ConnectError)."),
])
def test_a_network_failure_is_a_hunting_error(error, message):
    def handler(request):
        raise error

    with pytest.raises(HuntingError, match=re.escape(message)):
        _client(handler).run("AlertInfo", lookback_hours=1, timeout_seconds=30)


def test_an_answer_too_large_is_refused(monkeypatch):
    monkeypatch.setattr(transport, "MAX_RESPONSE_BYTES", 1000)
    handler, _ = _platform(query_responses=[httpx.Response(200, json={
        "schema": [], "results": [{"Text": "x" * 2000}]})])

    with pytest.raises(HuntingError, match=r"answered with more than 0 MB; ask for fewer rows or columns\.$"):
        _client(handler).run("AlertInfo", lookback_hours=1, timeout_seconds=30)


def test_the_factory_builds_defender_only_when_fully_configured(test_settings):
    assert build_hunting_clients(test_settings) == {}
    clients = build_hunting_clients(test_settings.model_copy(update=CONFIGURED))
    assert isinstance(clients["defender"], DefenderClient)
    local = build_hunting_clients(test_settings.model_copy(update={
        **CONFIGURED, "hunting_defender_graph_url": "http://127.0.0.1:8100",
        "hunting_defender_login_url": "http://security-api:8100"}))
    assert set(local) == {"defender"}


@pytest.mark.parametrize(("update", "message"), [
    ({"hunting_defender_client_secret": None}, "set HUNTING_DEFENDER_CLIENT_SECRET too, or unset them all"),
    ({"hunting_defender_tenant_id": "../common"}, "HUNTING_DEFENDER_TENANT_ID must be the tenant's id"),
    ({"hunting_defender_graph_url": "http://graph.example.com"}, "HUNTING_DEFENDER_GRAPH_URL must use https"),
    ({"hunting_defender_login_url": "https://login.example.com/tenant"}, "HUNTING_DEFENDER_LOGIN_URL must be an origin"),
])
def test_the_factory_refuses_a_half_or_unsafe_configuration(test_settings, update, message):
    settings = test_settings.model_copy(update={**CONFIGURED, **update})

    with pytest.raises(HuntingNotConfigured, match=message) as raised:
        build_hunting_clients(settings)
    assert SECRET not in str(raised.value)


def test_the_worker_will_not_start_with_hunting_half_configured(monkeypatch, capsys):
    monkeypatch.setenv("LLM_PROVIDER", "offline")
    monkeypatch.setenv("HUNTING_DEFENDER_TENANT_ID", "contoso.onmicrosoft.com")
    monkeypatch.chdir("tests")  # no api/.env here

    assert worker.main(["--once"]) == 2
    assert "Worker cannot start: Defender XDR hunting is half configured: set HUNTING_DEFENDER_CLIENT_ID, " \
           "HUNTING_DEFENDER_CLIENT_SECRET too" in capsys.readouterr().err


def test_a_saved_query_runs_on_the_fake_security_api_through_the_worker_and_is_recorded(
        db_client, db_session, monkeypatch, test_settings):
    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)
    db_client.put("/api/workflows/alert-counts", json=WORKFLOW)
    queued = db_client.post("/api/workflows/alert-counts/runs", json={"input": {}})
    fake = DefenderClient(tenant_id="local-tenant", client_id="local-hunting-client",
                          client_secret="local-hunting-secret", graph_url="http://security-api:8100",
                          login_url="http://security-api:8100", http_client=TestClient(fake_security_api))
    monkeypatch.setattr(worker, "build_hunting_clients", lambda settings: {"defender": fake})

    run_worker_once(monkeypatch, test_settings)

    run = db_client.get(f"/api/workflow-runs/{queued.json()['id']}").json()
    assert (run["status"], run["error"]) == ("succeeded", None)
    output = run["steps"][0]["output"]
    # The fake answers with AlertInfo's rows inside the 24-hour Timespan; it doesn't evaluate the summarize.
    assert [row["AlertId"] for row in output["rows"]] == ["da0001", "da0002", "da0003"]
    assert output["columns"][0] == {"name": "Timestamp", "type": "DateTime"}
    call = db_session.scalars(select(HuntingQueryCall)).one()
    assert (call.platform, call.query_name, call.query_version, call.run_id, call.step_id, call.status,
            call.row_count, call.error) == ("defender", "alerts_by_severity", 1, queued.json()["id"], "alerts",
                                            "succeeded", 3, None)
    assert call.finished_at >= call.started_at


def test_the_fake_security_api_fails_as_graph_does():
    client = DefenderClient(tenant_id="local-tenant", client_id="local-hunting-client",
                            client_secret="local-hunting-secret", graph_url="http://security-api:8100",
                            login_url="http://security-api:8100", http_client=TestClient(fake_security_api))
    wrong = DefenderClient(tenant_id="local-tenant", client_id="local-hunting-client", client_secret="wrong",
                           graph_url="http://security-api:8100", login_url="http://security-api:8100",
                           http_client=TestClient(fake_security_api))

    with pytest.raises(HuntingError, match="try again in 30 s"):
        client.run("AlertInfo // fake: throttle", lookback_hours=24, timeout_seconds=30)
    with pytest.raises(HuntingError, match="refused the query .*Failed to resolve table expression named 'Nope'"):
        client.run("Nope | take 1", lookback_hours=24, timeout_seconds=30)
    with pytest.raises(HuntingError, match="AADSTS7000215"):
        wrong.run("AlertInfo", lookback_hours=24, timeout_seconds=30)
    assert len(client.run("let x = 1;\nDeviceProcessEvents\n| take 1", lookback_hours=48, timeout_seconds=30).rows) == 1


def _calls(db_session):
    db_session.expire_all()
    return [(call.status, call.row_count, call.error) for call in
            db_session.scalars(select(HuntingQueryCall).order_by(HuntingQueryCall.id))]


def test_calls_past_the_days_cap_are_refused_and_recorded_without_being_sent(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)
    db_session.add(HuntingQueryCall(platform="defender", query_name="alerts_by_severity", query_version=1,
                                    status="succeeded", started_at=datetime.now(UTC) - timedelta(days=1)))
    db_session.commit()  # yesterday's call doesn't count
    client = FakeHuntingClient(COUNTS)
    registry = _registry(db_session, test_settings.model_copy(update={"hunting_max_calls_per_day": 2}), client)

    _run(registry)
    _run(registry)
    with pytest.raises(ToolError, match="Today's 2 security platform calls are used up"):
        _run(registry)
    with pytest.raises(ToolError, match="Today's 2 security platform calls are used up"):
        _run(registry)  # a refused call doesn't count, but doesn't free one either

    assert len(client.calls) == 2
    assert _calls(db_session)[1:] == [
        ("succeeded", 2, None), ("succeeded", 2, None),
        ("refused", None, "Today's 2 security platform calls are used up (HUNTING_MAX_CALLS_PER_DAY); nothing was sent. "
                          "Calls are allowed again after midnight UTC."),
        ("refused", None, "Today's 2 security platform calls are used up (HUNTING_MAX_CALLS_PER_DAY); nothing was sent. "
                          "Calls are allowed again after midnight UTC.")]


def test_a_cap_of_zero_sends_nothing(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)
    client = FakeHuntingClient(COUNTS)
    registry = _registry(db_session, test_settings.model_copy(update={"hunting_max_calls_per_day": 0}), client)

    with pytest.raises(ToolError, match=r"turned off on this platform \(HUNTING_MAX_CALLS_PER_DAY=0\)"):
        _run(registry)
    assert client.calls == []
    assert [status for status, _, _ in _calls(db_session)] == ["refused"]


def test_a_failed_call_is_recorded_with_its_error(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)
    client = FakeHuntingClient(HuntingError("Defender XDR refused the query (HTTP 400): bad\x1b[2J"))

    with pytest.raises(ToolError, match="refused the query"):
        _run(_registry(db_session, test_settings, client))
    assert _calls(db_session) == [("failed", None, "Defender XDR refused the query (HTTP 400): bad[2J")]


def test_nothing_is_recorded_where_no_platform_is_configured(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)

    with pytest.raises(ToolError, match="Hunting is not configured"):
        _run(db_client.app.state.workflow_registry)
    assert _calls(db_session) == []


def test_what_saving_approves_states_the_daily_cap(db_client, db_session):
    checked = db_client.post("/api/hunting-queries/alerts_by_severity/validate", json=ALERTS)

    assert ("Every call is recorded, and at most 50 security platform calls a day are sent across all saved hunting "
            "queries and platform reads such as defender_alerts (HUNTING_MAX_CALLS_PER_DAY); a step past that fails "
            "without sending.") in checked.json()["explanation"]["notices"]


def test_settings_default_to_hunting_off():
    settings = Settings(_env_file=None, database_url="postgresql+psycopg://x@127.0.0.1/x")
    assert (settings.hunting_defender_tenant_id, settings.hunting_max_calls_per_day) == (None, 50)
    assert settings.hunting_defender_graph_url == "https://graph.microsoft.com"


def test_a_compressed_answer_is_read_once():
    def gzipped(body):
        return httpx.Response(200, content=gzip.compress(json.dumps(body).encode()),
                              headers={"Content-Encoding": "gzip", "Content-Type": "application/json"})

    handler, _ = _platform(token_responses=[gzipped({"access_token": "t", "expires_in": 3600})],
                           query_responses=[gzipped(GRAPH)])

    assert _client(handler).run("AlertInfo", lookback_hours=1, timeout_seconds=30).rows == GRAPH["results"]


def test_a_slow_body_is_cut_off_at_the_deadline():
    clock = Clock()

    def chunks():
        yield b'{"schema": [], '
        clock.now += 31  # the next chunk arrives after the 30-second deadline
        yield b'"results": []}'

    handler, _ = _platform(query_responses=[httpx.Response(200, content=chunks())])

    with pytest.raises(HuntingError, match="did not answer in time"):
        _client(handler, clock).run("AlertInfo", lookback_hours=1, timeout_seconds=30)


def test_a_refused_token_is_explained_as_one():
    handler, _ = _platform(query_responses=[httpx.Response(401, json={"error": {"code": "InvalidAuthenticationToken"}})])

    with pytest.raises(HuntingError) as raised:
        _client(handler).run("AlertInfo", lookback_hours=1, timeout_seconds=30)
    assert str(raised.value) == "Defender XDR refused the app's token (HTTP 401); the next call signs in again."


def test_a_failed_sign_in_is_recorded_not_sent_and_does_not_use_up_the_day(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)
    handler, seen = _platform(token_responses=[httpx.Response(401, json={"error": "invalid_client"})] * 3)
    registry = _registry(db_session, test_settings.model_copy(update={"hunting_max_calls_per_day": 1}), _client(handler))

    for _ in range(3):
        with pytest.raises(ToolError, match="Signing in to Defender XDR failed"):
            _run(registry)

    assert [status for status, _, _ in _calls(db_session)] == ["not_sent"] * 3
    assert all(request.url.path.endswith("/token") for request in seen)  # the query never left


def test_a_call_that_cannot_be_recorded_still_returns_its_result(db_client, db_session, monkeypatch, test_settings):
    from app.hunting.calls import CallLog

    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)

    def broken(self, call_id, **outcome):
        raise RuntimeError("database went away")

    monkeypatch.setattr(CallLog, "finish", broken)
    assert _run(_registry(db_session, test_settings, FakeHuntingClient(COUNTS)))["row_count"] == 2
    with pytest.raises(ToolError, match="try again in 30 s"):
        _run(_registry(db_session, test_settings, FakeHuntingClient(HuntingError("throttled; try again in 30 s"))))
    assert [status for status, _, _ in _calls(db_session)] == ["running", "running"]  # still counted


def test_an_internal_failure_is_recorded_without_its_detail(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/alerts_by_severity", json=ALERTS)

    with pytest.raises(ValueError):
        _run(_registry(db_session, test_settings, FakeHuntingClient(ValueError("secret detail"))))
    assert _calls(db_session) == [("failed", None, "internal error (ValueError)")]


def test_two_workers_cannot_both_take_the_last_call(db_session, test_settings):
    import threading
    import time as clock_time

    from sqlalchemy.orm import sessionmaker

    from app.hunting.calls import CallLog

    def slow_now():
        clock_time.sleep(0.3)  # read after the lock is taken, so without it both would count before either inserts
        return datetime.now(UTC)

    calls = CallLog(sessionmaker(db_session.get_bind()), test_settings.model_copy(update={"hunting_max_calls_per_day": 1}),
                    clock=slow_now)
    outcomes = []

    def call():
        try:
            outcomes.append(calls.start(platform="defender", query_name="q", query_version=1, run_id=1, step_id="s"))
        except HuntingError:
            outcomes.append("refused")

    threads = [threading.Thread(target=call) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(status for status, _, _ in _calls(db_session)) == ["refused", "running"]


def test_the_day_starts_at_midnight_utc(db_session, test_settings):
    from sqlalchemy.orm import sessionmaker

    from app.hunting.calls import CallLog

    before = datetime(2026, 12, 6, 23, 59, 59, tzinfo=UTC)
    after = datetime(2026, 12, 7, 0, 0, 0, tzinfo=UTC)
    in_new_york = after.astimezone(__import__("zoneinfo").ZoneInfo("America/New_York"))  # still the 6th there
    settings = test_settings.model_copy(update={"hunting_max_calls_per_day": 1})
    factory = sessionmaker(db_session.get_bind())

    CallLog(factory, settings, clock=lambda: before).start(platform="defender", query_name="q", query_version=1,
                                                           run_id=1, step_id="s")
    CallLog(factory, settings, clock=lambda: after).start(platform="defender", query_name="q", query_version=1,
                                                          run_id=1, step_id="s")
    with pytest.raises(HuntingError, match="used up"):
        CallLog(factory, settings, clock=lambda: in_new_york).start(platform="defender", query_name="q",
                                                                    query_version=1, run_id=1, step_id="s")


def test_what_saving_approves_says_hunting_is_off_at_a_cap_of_zero(db_session, test_settings):
    from app.hunting.document import check_hunting_query
    from app.hunting.explain import explain_hunting_query
    from app.workflows.query_explain import Callers

    explanation = explain_hunting_query(
        check_hunting_query({"name": "alerts_by_severity", **ALERTS}),
        test_settings.model_copy(update={"hunting_max_calls_per_day": 0}), latest_version=None,
        used_by=Callers(workflows=[], skills=[]))

    assert explanation.notices[1].startswith("Calls to security platforms are turned off on this platform "
                                             "(HUNTING_MAX_CALLS_PER_DAY=0)")
