"""Reading alerts from a security platform (assistant authoring increment 7.5): the Defender XDR client's alerts_v2
request and the fake security API's answer to it. Nothing here reaches the network: the client talks to an
httpx.MockTransport or to the fake API in process."""

from datetime import UTC, datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app.hunting.client import DisabledHuntingClient, HuntingError
from app.hunting.defender import DefenderClient
from stand_ins import defender_alerts, security_api
from stand_ins.security_api import app as fake_security_api
from tests.test_hunting_platform import GRAPH, _client, _platform

NOW = datetime(2026, 12, 6, 9, 30, tzinfo=UTC)


def _alert(alert_id: str, created: str) -> dict:
    return {"id": alert_id, "createdDateTime": created}


def _answer(*alerts: dict, next_link: bool = False) -> httpx.Response:
    body = {"value": list(alerts)}
    if next_link:
        body["@odata.nextLink"] = "https://graph.example/v1.0/security/alerts_v2?$skip=3"
    return httpx.Response(200, json=body)


def _read(client, **kwargs):
    arguments = {"created_after": NOW - timedelta(hours=24), "top": 50, "timeout_seconds": 30} | kwargs
    return client.list_alerts(**arguments)


@pytest.mark.parametrize(("statuses", "severities", "expected"), [
    ((), (), "createdDateTime ge 2026-12-05T09:30:00Z"),
    (("new", "inProgress"), (), "createdDateTime ge 2026-12-05T09:30:00Z and (status eq 'new' or status eq "
                                "'inProgress')"),
    ((), ("high",), "createdDateTime ge 2026-12-05T09:30:00Z and (severity eq 'high')"),
    (("resolved", "resolved"), ("low", "high"), "createdDateTime ge 2026-12-05T09:30:00Z and (status eq 'resolved') "
                                                "and (severity eq 'low' or severity eq 'high')"),
])
def test_an_alert_read_is_one_get_with_a_filter_built_only_from_known_values(statuses, severities, expected):
    handler, seen = _platform(query_responses=[_answer()])

    _read(_client(handler), statuses=statuses, severities=severities)

    sign_in, read = seen
    assert read.method == "GET"
    assert (read.url.scheme, read.url.host, read.url.path) == ("https", "graph.example", "/v1.0/security/alerts_v2")
    assert dict(read.url.params) == {"$filter": expected, "$top": "51"}
    assert read.headers["Authorization"] == "Bearer token-1"


def test_alerts_come_back_newest_first_and_cut_to_the_limit_with_more_said():
    handler, _ = _platform(query_responses=[
        _answer(_alert("a", "2026-12-06T01:00:00Z"), _alert("c", "2026-12-06T09:00:00.1234567Z"),
                _alert("b", "2026-12-06T05:00:00Z")),
        _answer(_alert("a", "2026-12-06T01:00:00Z"), _alert("b", "2026-12-06T05:00:00Z")),
        _answer(_alert("a", "2026-12-06T01:00:00Z"), next_link=True)])
    client = _client(handler)

    cut = _read(client, top=2)
    exact = _read(client, top=2)
    linked = _read(client, top=2)

    assert ([item["id"] for item in cut.items], cut.more) == (["c", "b"], True)
    assert ([item["id"] for item in exact.items], exact.more) == (["b", "a"], False)
    assert ([item["id"] for item in linked.items], linked.more) == (["a"], True)


def test_alerts_in_the_same_second_are_ordered_by_their_fraction_and_untimed_ones_go_last():
    handler, _ = _platform(query_responses=[_answer(
        _alert("x", "2026-12-06T09:00:00Z"), _alert("none", None), _alert("y", "2026-12-06T09:00:00.5Z"),
        _alert("z", "2026-12-06T09:00:00.51Z"), _alert("odd", "yesterday"))])

    page = _read(_client(handler))

    assert [item["id"] for item in page.items] == ["z", "y", "x", "none", "odd"]


def test_the_filter_is_built_from_the_clients_own_values_whatever_the_caller_passes():
    handler, seen = _platform(query_responses=[_answer()])

    _read(_client(handler), statuses=(value for value in ["resolved", "new"]),
          created_after=datetime(2026, 12, 6, 11, 30, tzinfo=timezone(timedelta(hours=2))))

    assert seen[1].url.params["$filter"] == ("createdDateTime ge 2026-12-06T09:30:00Z and (status eq 'new' or "
                                             "status eq 'resolved')")


def test_a_refused_token_is_dropped_by_an_alert_read_too():
    handler, seen = _platform(query_responses=[httpx.Response(401), _answer()])
    client = _client(handler)

    with pytest.raises(HuntingError, match="HTTP 401"):
        _read(client)
    _read(client)

    assert [request.url.path.rsplit("/", 1)[-1] for request in seen] == ["token", "alerts_v2", "token", "alerts_v2"]


def test_hunting_queries_and_alert_reads_share_one_token():
    handler, seen = _platform(query_responses=[httpx.Response(200, json=GRAPH), _answer()])
    client = _client(handler)

    client.run("AlertInfo", lookback_hours=1, timeout_seconds=30)
    _read(client)

    assert [request.url.path.rsplit("/", 1)[-1] for request in seen] == ["token", "runHuntingQuery", "alerts_v2"]


@pytest.mark.parametrize(("response", "message"), [
    (httpx.Response(403, json={"error": {"code": "Forbidden", "message": "Missing role"}}),
     "Defender XDR refused the app's access (HTTP 403): the app registration needs the SecurityAlert.Read.All "
     "application permission, with admin consent."),
    (httpx.Response(429, headers={"Retry-After": "12"}), "Defender XDR is throttling alert reads (HTTP 429); try "
                                                         "again in 12 s."),
    (httpx.Response(400, json={"error": {"code": "BadRequest", "message": "Invalid filter clause"}}),
     "Defender XDR refused the alert read (HTTP 400): BadRequest: Invalid filter clause."),
    (httpx.Response(200, json={"value": [1, 2]}), "Defender XDR answered without a list of objects."),
    (httpx.Response(200, json={"schema": []}), "Defender XDR answered without a list of objects."),
    (httpx.Response(200, text="[]"), "Defender XDR answered with something other than a JSON object."),
    (httpx.Response(307, headers={"Location": "https://elsewhere.example/"}),
     "Defender XDR answered with a redirect (HTTP 307), which is not followed."),
])
def test_a_failed_alert_read_is_a_hunting_error_the_step_can_show(response, message):
    handler, _ = _platform(query_responses=[response])

    with pytest.raises(HuntingError) as raised:
        _read(_client(handler))

    assert str(raised.value) == message
    assert raised.value.sent


@pytest.mark.parametrize("arguments", [
    {"statuses": ["closed"]}, {"severities": ["critical"]}, {"statuses": ["new') or (true"]},
    {"created_after": datetime(2026, 12, 5)}, {"top": 0}])
def test_a_value_the_client_does_not_know_is_never_sent(arguments):
    handler, seen = _platform()

    with pytest.raises(ValueError):
        _read(_client(handler), **arguments)

    assert seen == []


def test_reading_alerts_without_a_platform_says_so():
    with pytest.raises(HuntingError, match=r"^Reading alerts is not configured for Defender XDR here; nothing was "
                                           r"sent\."):
        _read(DisabledHuntingClient("defender"))


# The fake security API, with its alert clock pinned. Counted by hand from defender_data.ALERTS and
# defender_alerts._STATE: created 2, 5, 20, 30, 100 and 400 hours before the clock; da0001 new/high, da0002
# inProgress/high, da0003 new/medium, da0004 resolved/medium, da0005 resolved/low, da0006 inProgress/informational.

@pytest.fixture
def fake(monkeypatch) -> DefenderClient:
    monkeypatch.setattr(security_api, "alerts_clock", lambda: NOW)
    return DefenderClient(tenant_id="tenant-1", client_id=security_api.CLIENT_ID,
                          client_secret=security_api.CLIENT_SECRET, graph_url="http://security-api:8100",
                          login_url="http://security-api:8100", http_client=TestClient(fake_security_api))


@pytest.mark.parametrize(("hours", "statuses", "severities", "top", "ids", "more"), [
    (24, ["new", "inProgress"], ["high"], 50, ["da0001", "da0002"], False),
    (24, [], [], 50, ["da0001", "da0002", "da0003"], False),
    (200, ["resolved"], [], 50, ["da0004", "da0005"], False),
    (500, [], [], 50, ["da0001", "da0002", "da0003", "da0004", "da0005", "da0006"], False),
    (500, ["inProgress"], ["informational", "high"], 50, ["da0002", "da0006"], False),
    (500, [], [], 2, ["da0001", "da0002"], True),
    (1, [], [], 50, [], False),
])
def test_the_fake_answers_an_alert_read_as_counted_by_hand(fake, hours, statuses, severities, top, ids, more):
    page = _read(fake, created_after=NOW - timedelta(hours=hours), statuses=statuses, severities=severities, top=top)

    assert [item["id"] for item in page.items] == ids
    assert page.more is more


def test_the_fakes_alerts_have_the_alerts_v2_properties(fake):
    first = _read(fake).items[0]

    assert first == defender_alerts.alerts(NOW)[0]
    assert first["createdDateTime"] == "2026-12-06T07:30:00.0000000Z"
    assert (first["status"], first["severity"], first["detectorId"]) == ("new", "high", "dd-ps-encoded")


def test_the_fake_refuses_an_alert_read_it_does_not_understand(fake):
    fake.list_alerts(created_after=NOW, top=1, timeout_seconds=30)  # signs in
    http = TestClient(fake_security_api)
    token = fake._token[0]

    signed = {"Authorization": f"Bearer {token}"}
    since = "createdDateTime ge 2026-12-05T09:30:00Z"
    unknown = http.get("/v1.0/security/alerts_v2", params={"$filter": since, "$top": "5",
                                                            "$orderby": "createdDateTime desc"}, headers=signed)
    odd = http.get("/v1.0/security/alerts_v2", params={"$filter": "status eq 'new'", "$top": "5"}, headers=signed)
    closed = http.get("/v1.0/security/alerts_v2", params={"$filter": f"{since} and (status eq 'closed')",
                                                           "$top": "5"}, headers=signed)
    odd_top = http.get("/v1.0/security/alerts_v2", params={"$filter": since, "$top": "²"}, headers=signed)
    anonymous = http.get("/v1.0/security/alerts_v2", params={"$top": "5"})

    assert unknown.status_code == odd.status_code == closed.status_code == odd_top.status_code == 400
    assert "$orderby" in unknown.json()["error"]["message"]
    assert anonymous.status_code == 401


def test_the_fakes_next_link_gives_the_rest(fake):
    fake.list_alerts(created_after=NOW, top=1, timeout_seconds=30)  # signs in
    http = TestClient(fake_security_api)
    signed = {"Authorization": f"Bearer {fake._token[0]}"}

    first = http.get("/v1.0/security/alerts_v2", params={"$filter": "createdDateTime ge 2026-12-05T09:30:00Z",
                                                          "$top": "2"}, headers=signed).json()
    rest = http.get(first["@odata.nextLink"], headers=signed).json()

    assert [alert["id"] for alert in first["value"] + rest["value"]] == ["da0001", "da0002", "da0003"]
    assert "@odata.nextLink" not in rest
