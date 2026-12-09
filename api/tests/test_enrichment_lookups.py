"""VirusTotal lookups (app/enrichment/): the client against the fake security API, the factory, and the
`virustotal_lookup` tool with its call log, caps and cache against the test database. Nothing reaches the network."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.enrichment.calls import LookupLog
from app.enrichment.factory import LookupNotConfigured, build_lookup_clients
from app.enrichment.indicators import Indicator
from app.enrichment.tools import virustotal_tool
from app.enrichment.virustotal import LookupFailed, VirusTotalClient
from app.models import LookupCall
from app.workflows import build_registry
from stand_ins import security_api, virustotal_data
from workflow_engine import ToolContext, ToolError

KEY = "local-virustotal-key"
LOADER = virustotal_data.LOADER["sha256"]


def fake_client(key: str = KEY) -> VirusTotalClient:
    return VirusTotalClient(url="http://security-api:8100", api_key=key, http_client=TestClient(security_api.app))


class Counting:
    """A client that counts what it was asked to send."""

    def __init__(self, inner):
        self.inner, self.sent = inner, []

    def link(self, indicator):
        return self.inner.link(indicator)

    def lookup(self, indicator, *, timeout_seconds):
        self.sent.append(indicator.value)
        return self.inner.lookup(indicator, timeout_seconds=timeout_seconds)


def test_the_client_reads_each_kind_from_the_fake():
    client = fake_client()

    assert client.lookup(Indicator("hash", LOADER), timeout_seconds=5)["last_analysis_stats"]["malicious"] == 41
    assert client.lookup(Indicator("hash", virustotal_data.LOADER["md5"]), timeout_seconds=5)["size"] == 482_304
    assert client.lookup(Indicator("domain", "update-check.example.net"), timeout_seconds=5)["reputation"] == -12
    assert client.lookup(Indicator("ip", "8.8.8.8"), timeout_seconds=5)["as_owner"] == "GOOGLE"
    assert client.lookup(Indicator("url", virustotal_data.PAYLOAD_URL), timeout_seconds=5)["reputation"] == -5
    assert client.lookup(Indicator("domain", "unknown.example.net"), timeout_seconds=5) is None
    assert client.link(Indicator("domain", "update-check.example.net")) == \
        "http://security-api:8100/gui/domain/update-check.example.net"


def test_the_clients_errors_name_the_status_and_never_the_key():
    with pytest.raises(LookupFailed) as refused:
        fake_client("wrong-key").lookup(Indicator("hash", LOADER), timeout_seconds=5)
    assert str(refused.value) == ("VirusTotal refused the API key; check VIRUSTOTAL_API_KEY "
                                  "(HTTP 401, WrongCredentialsError).")
    assert "wrong-key" not in str(refused.value)
    with pytest.raises(LookupFailed) as throttled:
        fake_client().lookup(Indicator("domain", virustotal_data.THROTTLED), timeout_seconds=5)
    assert str(throttled.value) == ("VirusTotal's quota for this key is used up; try again later "
                                    "(HTTP 429, QuotaExceededError).")
    with pytest.raises(LookupFailed) as broken:
        fake_client().lookup(Indicator("domain", virustotal_data.BROKEN), timeout_seconds=5)
    assert str(broken.value) == "VirusTotal answered HTTP 500 (HTTP 500, TransientError)."


def test_only_virustotals_own_404_means_unknown():
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="<html>Not Found</html>", headers={"Content-Type": "text/html"})

    client = VirusTotalClient(url="https://vt.example.org", api_key="k",
                              http_client=httpx.Client(transport=httpx.MockTransport(answer)))
    with pytest.raises(LookupFailed, match="HTTP 404"):
        client.lookup(Indicator("hash", LOADER), timeout_seconds=5)


def test_the_client_only_ever_sends_a_get_to_the_exact_path_and_follows_no_redirect():
    seen = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, str(request.url), request.headers.get("x-apikey")))
        return httpx.Response(302, headers={"Location": "https://elsewhere.example.org/"})

    client = VirusTotalClient(url="https://vt.example.org", api_key="k",
                              http_client=httpx.Client(transport=httpx.MockTransport(answer)))
    with pytest.raises(LookupFailed) as redirected:
        client.lookup(Indicator("url", "https://a.example.net/x?y=1"), timeout_seconds=5)

    assert seen == [("GET", "https://vt.example.org/api/v3/urls/aHR0cHM6Ly9hLmV4YW1wbGUubmV0L3g_eT0x", "k")]
    assert str(redirected.value) == "VirusTotal answered HTTP 302 (HTTP 302)."


def test_the_factory_builds_a_client_only_with_a_key_and_a_safe_origin(test_settings):
    assert build_lookup_clients(test_settings.model_copy(update={"virustotal_api_key": None})) == {}
    keyed = test_settings.model_copy(update={"virustotal_api_key": SecretStr(KEY), "virustotal_url": "http://127.0.0.1:8100"})
    assert set(build_lookup_clients(keyed)) == {"virustotal"}
    with pytest.raises(LookupNotConfigured, match="VIRUSTOTAL_URL must use https"):
        build_lookup_clients(keyed.model_copy(update={"virustotal_url": "http://evil.example.com"}))
    with pytest.raises(LookupNotConfigured, match="with no path"):
        build_lookup_clients(keyed.model_copy(update={"virustotal_url": "https://www.virustotal.com/api"}))


@pytest.fixture
def session_factory(db_session):
    return sessionmaker(db_session.get_bind())


def calls(session_factory) -> list[LookupCall]:
    with session_factory() as session:
        return list(session.scalars(select(LookupCall).order_by(LookupCall.id)))


def run(tool, **given):
    return tool.run(tool.input_model.model_validate(given), ToolContext(run_id=5, step_id="enrich")).model_dump(mode="json")


def test_without_a_client_the_tool_fails_saying_so_and_records_nothing(session_factory, test_settings):
    tool = build_registry(session_factory, test_settings).get("virustotal_lookup")
    assert tool.for_agents is False
    with pytest.raises(ToolError, match="VirusTotal is not configured here; nothing was sent"):
        run(tool, indicator_type="hash", indicator=LOADER)
    assert calls(session_factory) == []


def test_a_lookup_is_recorded_summarised_and_then_answered_from_the_cache(session_factory, test_settings):
    client = Counting(fake_client())
    tool = build_registry(session_factory, test_settings, lookups={"virustotal": client}).get("virustotal_lookup")

    found = run(tool, indicator_type="hash", indicator=LOADER.upper())
    again = run(tool, indicator_type="hash", indicator=LOADER)
    missing = run(tool, indicator_type="domain", indicator="nothing[.]example[.]net")
    missing_again = run(tool, indicator_type="domain", indicator="nothing.example.net")

    assert client.sent == [LOADER, "nothing.example.net"]  # each sent once
    assert {key: found[key] for key in ("indicator", "found", "malicious", "suspicious", "reputation", "threat_label",
                                        "file_type", "meaningful_name", "tags", "cached", "untrusted")} == {
        "indicator": LOADER, "found": True, "malicious": 41, "suspicious": 2, "reputation": -37,
        "threat_label": "trojan.lantern/loader", "file_type": "Win32 EXE", "meaningful_name": "update-check.exe",
        "tags": ["peexe", "signed", "spreader"], "cached": False, "untrusted": True}
    assert found["last_analysis_at"] == "2026-12-01T12:00:00Z"
    assert (again["cached"], again["malicious"]) == (True, 41)
    assert (missing["found"], missing["malicious"], missing_again["cached"]) == (False, None, True)
    rows = calls(session_factory)
    assert [(row.status, row.indicator, row.run_id, row.step_id) for row in rows] == [
        ("succeeded", LOADER, 5, "enrich"), ("cached", LOADER, 5, "enrich"),
        ("not_found", "nothing.example.net", 5, "enrich"), ("cached", "nothing.example.net", 5, "enrich")]
    assert KEY not in repr([(row.result, row.error) for row in rows]) + repr(found)


def test_a_domain_answer_keeps_registration_and_categories(session_factory, test_settings):
    tool = build_registry(session_factory, test_settings, lookups={"virustotal": fake_client()}).get("virustotal_lookup")
    domain = run(tool, indicator_type="domain", indicator="update-check.example.net")
    address = run(tool, indicator_type="ip", indicator="8.8.8.8")

    assert (domain["registrar"], domain["domain_created_at"], domain["categories"]) == (
        "Example Registrar, Inc.", "2026-11-22T12:00:00Z", ["command and control", "malware"])
    assert (address["asn"], address["as_owner"], address["country"], address["harmless"]) == (15169, "GOOGLE", "US", 63)


def test_an_internal_indicator_is_refused_before_anything_is_sent(session_factory, test_settings):
    client = Counting(fake_client())
    settings = test_settings.model_copy(update={"lookup_internal_domains": "acme-intra.com"})
    tool = build_registry(session_factory, settings, lookups={"virustotal": client}).get("virustotal_lookup")

    for kind, value in (("ip", "10.1.2.3"), ("domain", "sp.acme-intra.com"), ("url", "https://u:p@x.example.net/")):
        with pytest.raises(ToolError, match="^Not looked up: .* Nothing was sent.$"):
            run(tool, indicator_type=kind, indicator=value)
    assert client.sent == [] and calls(session_factory) == []


def test_the_days_cap_refuses_without_sending_and_failures_are_recorded(session_factory, test_settings):
    client = Counting(fake_client())
    off = test_settings.model_copy(update={"virustotal_max_calls_per_day": 0})
    tool = build_registry(session_factory, off, lookups={"virustotal": client}).get("virustotal_lookup")
    with pytest.raises(ToolError, match=r"turned off on this platform \(VIRUSTOTAL_MAX_CALLS_PER_DAY=0\)"):
        run(tool, indicator_type="hash", indicator=LOADER)

    two = test_settings.model_copy(update={"virustotal_max_calls_per_day": 2, "lookup_cache_hours": 0})
    tool = build_registry(session_factory, two, lookups={"virustotal": client}).get("virustotal_lookup")
    with pytest.raises(ToolError, match="quota for this key is used up"):
        run(tool, indicator_type="domain", indicator=virustotal_data.THROTTLED)  # sent: counts
    run(tool, indicator_type="hash", indicator=LOADER)
    with pytest.raises(ToolError, match="Today's 2 VirusTotal lookups are used up"):
        run(tool, indicator_type="hash", indicator=LOADER)

    assert client.sent == [virustotal_data.THROTTLED, LOADER]
    assert [row.status for row in calls(session_factory)] == ["refused", "failed", "succeeded", "refused"]


def test_a_lookup_waits_for_the_minutes_calls_to_free_up(session_factory, test_settings):
    now = [datetime(2026, 12, 9, 12, 0, tzinfo=UTC)]
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        now[0] += timedelta(seconds=seconds)

    settings = test_settings.model_copy(update={"virustotal_max_calls_per_minute": 2, "lookup_cache_hours": 0})
    log = LookupLog(session_factory, settings, clock=lambda: now[0], sleep=sleep)
    client = Counting(fake_client())
    tool = virustotal_tool(client, log, "limits", lambda: (), clock=lambda: now[0])

    run(tool, indicator_type="hash", indicator=LOADER)
    now[0] += timedelta(seconds=10)
    run(tool, indicator_type="ip", indicator="8.8.8.8")
    now[0] += timedelta(seconds=10)
    run(tool, indicator_type="domain", indicator="cdn.example.org")  # the minute is full: waits for the first

    assert slept == [40.5]
    assert [row.started_at for row in calls(session_factory)][-1] == datetime(2026, 12, 9, 12, 1, 0, 500000, tzinfo=UTC)
    assert len(client.sent) == 3


def test_agents_may_not_call_lookups_and_the_tools_are_listed(db_client):
    skill = {"slug": "enricher", "name": "Enricher", "model_tier": "fast", "instructions": "Look things up.",
             "allowed_tools": ["virustotal_lookup"], "limits": {"max_turns": 4, "max_step_tokens": 20000},
             "input_schema": {"type": "object", "properties": {}}, "output_schema": {"type": "object", "properties": {}}}
    refused = db_client.put("/api/skills/enricher", json=skill)
    assert refused.status_code == 422
    assert any("virustotal_lookup" in error for error in refused.json()["detail"]["errors"])

    tools = {tool["name"]: tool for tool in db_client.get("/api/tools").json()}
    assert (tools["virustotal_lookup"]["for_agents"], tools["select_indicators"]["for_agents"]) == (False, True)
    assert "lookups a day and" in tools["virustotal_lookup"]["description"]


ENRICH = {
    "slug": "enrich-iocs", "name": "Enrich IOCs",
    "inputs": [{"name": "iocs", "type": "array"}],
    "steps": [
        {"id": "pick", "type": "tool", "tool": "select_indicators", "input": {"items": "$input.iocs", "limit": 5}},
        {"id": "enrich", "type": "for_each", "items": "$steps.pick.output.indicators", "max_items": 5, "steps": [
            {"id": "lookup", "type": "tool", "tool": "virustotal_lookup",
             "input": {"indicator_type": "$item.type", "indicator": "$item.value"}}]},
    ],
}


def test_a_workflow_picks_indicators_and_looks_each_up_through_the_worker(db_client, session_factory, monkeypatch,
                                                                            test_settings):
    from tests.test_workflows_api import run_worker_once
    from app import worker

    monkeypatch.setattr(worker, "build_lookup_clients", lambda settings: {"virustotal": fake_client()})
    assert db_client.put("/api/workflows/enrich-iocs", json=ENRICH).status_code == 201
    iocs = [{"type": "hash", "value": LOADER, "sentence": "…"}, {"type": "ip", "value": "10.0.0.8", "sentence": "…"},
            {"type": "domain", "value": "update-check[.]example[.]net", "sentence": "…"},
            {"type": "domain", "value": virustotal_data.THROTTLED, "sentence": "…"}]
    run_id = db_client.post("/api/workflows/enrich-iocs/runs", json={"input": {"iocs": iocs}}).json()["id"]

    run_worker_once(monkeypatch, test_settings)

    run = db_client.get(f"/api/workflow-runs/{run_id}").json()
    assert run["status"] == "partially_succeeded"  # the throttled lookup failed; the others carried on
    steps = {(step["step_id"], step["item_key"]): step for step in run["steps"]}
    assert steps[("pick", "")]["output"]["left_out"] == [
        {"type": "ip", "value": "10.0.0.8", "reason": "a private or reserved address is never sent"}]
    items = steps[("enrich", "")]["output"]["items"]
    assert [(item["status"], (item["outputs"].get("lookup") or {}).get("malicious")) for item in items] == [
        ("succeeded", 41), ("succeeded", 9), ("failed", None)]
    assert "quota for this key is used up" in items[2]["error"]
    assert [row.status for row in calls(session_factory)] == ["succeeded", "succeeded", "failed"]


def test_cached_answers_dont_count_against_the_day_and_a_full_minute_gives_up_after_90_seconds(session_factory,
                                                                                            test_settings):
    client = Counting(fake_client())
    two = test_settings.model_copy(update={"virustotal_max_calls_per_day": 2, "lookup_cache_hours": 24})
    tool = build_registry(session_factory, two, lookups={"virustotal": client}).get("virustotal_lookup")
    run(tool, indicator_type="hash", indicator=LOADER)
    run(tool, indicator_type="hash", indicator=LOADER)  # cached: not counted
    run(tool, indicator_type="ip", indicator="8.8.8.8")  # the day's second lookup
    assert client.sent == [LOADER, "8.8.8.8"]

    now = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)  # after the lookups above, which ran on the database's clock
    slept = []
    one = test_settings.model_copy(update={"virustotal_max_calls_per_minute": 1, "lookup_cache_hours": 0})
    log = LookupLog(session_factory, one, clock=lambda: now, sleep=slept.append)  # the clock never moves on
    tool = virustotal_tool(client, log, "limits", lambda: (), clock=lambda: now)
    run(tool, indicator_type="domain", indicator="cdn.example.org")
    with pytest.raises(ToolError, match="stayed in use for 90 seconds; nothing was sent"):
        run(tool, indicator_type="domain", indicator="update-check.example.net")
    assert slept == [60.5]  # waited once; a second wait would pass 90 seconds
    assert client.sent[-1] == "cdn.example.org"
    assert calls(session_factory)[-1].status == "refused"
