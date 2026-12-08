"""Running XQL on XSIAM (assistant authoring increment 7.6.3): `XsiamClient.run` starts a query, polls its results
until it has finished within one deadline, and maps them; the saved hunting query tool reads `more` as `truncated`.
Everything runs on an httpx.MockTransport and a fake clock whose sleep only moves the time: nothing waits and nothing
reaches a network."""

import hashlib
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app import worker
from app.hunting.client import HuntingError, HuntingResult
from app.hunting.xsiam import XsiamClient
from app.models import HuntingQueryCall
from app.workflows import build_registry
from stand_ins import security_api
from stand_ins.security_api import app as fake_security_api
from tests.fakes import FakeHuntingClient
from tests.test_hunting_queries import XSIAM, _run
from tests.test_workflows_api import run_worker_once
from workflow_engine import ToolError

KEY = "xsiam-key-value"
QUERY = "dataset = xdr_data\n| fields agent_hostname\n| limit 201"
CORPUS = Path(__file__).parent / "fixtures" / "hunting" / "xsiam"


class Clock:
    def __init__(self):
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def _started(query_id="q-1") -> httpx.Response:
    return httpx.Response(200, json={"reply": query_id})


def _status(status: str, **reply) -> httpx.Response:
    return httpx.Response(200, json={"reply": {"status": status, **reply}})


def _success(*rows: dict, count: int | None = None) -> httpx.Response:
    return _status("SUCCESS", number_of_results=len(rows) if count is None else count,
                   query_cost={"1": 0.01}, remaining_quota=1000.0, results={"data": list(rows)})


def _client(*responses: httpx.Response, request_seconds: float = 0.0
            ) -> tuple[XsiamClient, list[httpx.Request], Clock]:
    """A client on a MockTransport answering `responses` in turn, then PENDING; each request takes
    `request_seconds` of the fake clock's time."""
    seen, answers, clock = [], iter(responses), Clock()

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        clock.now += request_seconds
        return next(answers, _status("PENDING"))

    client = XsiamClient(url="https://api-acme.xdr.example", key_id="7", key=KEY,
                         http_client=httpx.Client(transport=httpx.MockTransport(handler)), clock=clock,
                         wall=lambda: 1_796_000_000.0, sleep=clock.sleep)
    return client, seen, clock


def test_a_query_is_started_then_polled_with_signed_requests_until_it_succeeds():
    client, seen, clock = _client(_started(), _status("PENDING"),
                                  _success({"agent_hostname": "ws-1", "n": None}, {"agent_hostname": "ws-2", "n": 3}))

    result = client.run(QUERY, lookback_hours=24, timeout_seconds=60)

    start, first, second = seen
    assert (start.method, str(start.url)) == ("POST", "https://api-acme.xdr.example/public_api/v1/xql/start_xql_query")
    assert json.loads(start.content) == {"request_data": {"query": QUERY, "timeframe": {"relativeTime": 86_400_000}}}
    assert str(first.url) == "https://api-acme.xdr.example/public_api/v1/xql/get_query_results"
    assert json.loads(first.content) == json.loads(second.content) == {
        "request_data": {"query_id": "q-1", "pending_flag": True, "format": "json"}}
    for request in seen:
        nonce, timestamp = request.headers["x-xdr-nonce"], request.headers["x-xdr-timestamp"]
        assert request.headers["Authorization"] == hashlib.sha256(f"{KEY}{nonce}{timestamp}".encode()).hexdigest()
        assert KEY not in str(request.headers) + request.content.decode()
    assert clock.slept == [1.0]
    assert result == HuntingResult(
        columns=[{"name": "agent_hostname", "type": "string"}, {"name": "n", "type": "number"}],
        rows=[{"agent_hostname": "ws-1", "n": None}, {"agent_hostname": "ws-2", "n": 3}], more=False)


def test_polls_back_off_to_five_seconds():
    client, _, clock = _client(_started(), *[_status("PENDING")] * 5, _success())

    client.run(QUERY, lookback_hours=1, timeout_seconds=60)

    assert clock.slept == [1.0, 2.0, 4.0, 5.0, 5.0]


def test_a_query_still_running_at_the_deadline_fails_without_waiting_past_it():
    client, seen, clock = _client(_started())  # PENDING for ever after the start

    with pytest.raises(HuntingError) as raised:
        client.run(QUERY, lookback_hours=1, timeout_seconds=10)

    assert str(raised.value) == ("XSIAM had not finished the query after 10 s (HUNTING_TIMEOUT_SECONDS). It may still "
                                 "be running on the tenant and using its quota; no cancel is sent.")
    assert raised.value.sent is True
    assert (clock.slept, sum(clock.slept)) == ([1.0, 2.0, 4.0, 3.0], 10.0)
    assert len(seen) == 5  # the start and four polls


def test_the_requests_own_time_counts_against_the_one_deadline():
    client, seen, clock = _client(_started(), _status("PENDING"), _status("PENDING"), _success(),
                                  request_seconds=2.0)

    client.run(QUERY, lookback_hours=1, timeout_seconds=60)

    assert (len(seen), clock.slept, clock.now - 1000.0) == (4, [1.0, 2.0], 11.0)


def test_a_poll_cut_off_by_the_deadline_still_says_the_query_may_be_running():
    # start 0-0.5, poll 0.5-1, sleep 1, poll 2-2.5, sleep 2, poll 4.5-5, sleep 4, poll 9-9.5, sleep 5 to 14.5,
    # then a poll that would end at 15.0, past the deadline at 14.7
    client, seen, _ = _client(_started(), request_seconds=0.5)

    with pytest.raises(HuntingError) as raised:
        client.run(QUERY, lookback_hours=1, timeout_seconds=14.7)

    assert str(raised.value).startswith("XSIAM had not finished the query after 14.7 s (HUNTING_TIMEOUT_SECONDS). "
                                        "It may still be running on the tenant")
    assert len(seen) == 6


def test_a_numeric_query_id_is_polled_as_text():
    client, seen, _ = _client(_started(12345), _success())

    client.run(QUERY, lookback_hours=1, timeout_seconds=60)

    assert json.loads(seen[1].content)["request_data"]["query_id"] == "12345"


def test_more_results_than_rows_says_more():
    client, _, _ = _client(_started(), _success({"a": 1}, count=4))

    assert client.run(QUERY, lookback_hours=1, timeout_seconds=60).more is True


@pytest.mark.parametrize(("responses", "message"), [
    ([_started(), _status("FAIL", error={"q-1": "ERR_SYNTAX", "validation_message": "Unknown field: nope"})],
     "XSIAM could not run the query: q-1: ERR_SYNTAX; validation_message: Unknown field: nope"),
    ([_started(), _status("FAIL", error_message="Query timed out")], "XSIAM could not run the query: Query timed out"),
    ([_started(), _status("FAIL")], "XSIAM could not run the query: no reason given"),
    ([_started(), _status("SUCCESS", number_of_results=1500, results={"stream_id": "s-1"})],
     "XSIAM answered with more than 1,000 results as a stream, which is not read; ask for fewer rows."),
    ([_started(), _status("SUCCESS", results={"data": "rows"})], "XSIAM answered without the query's rows."),
    ([_started(), _status("DONE")], "XSIAM answered without the query's status."),
    ([httpx.Response(200, json={"reply": {"query_id": "q"}})], "XSIAM started the query without saying its id."),
    ([httpx.Response(200, json={"reply": True})], "XSIAM started the query without saying its id."),
    ([httpx.Response(500, json={"reply": {"err_code": 500, "err_msg": "Reached max allowed amount of parallel "
                                                                      "running queries"}})],
     "XSIAM is already running as many queries as it allows (HTTP 500); try again later."),
    ([httpx.Response(401, json={"reply": {"err_code": 401, "err_msg": "Public API request unauthorized"}})],
     "XSIAM refused the API key (HTTP 401): 401: Public API request unauthorized; check HUNTING_XSIAM_API_KEY_ID "
     "and HUNTING_XSIAM_API_KEY (an advanced key), and that this machine's clock is right."),
    ([httpx.Response(403, json={})], "XSIAM refused the API key's access (HTTP 403): its role needs to run XQL queries."),
    ([httpx.Response(429, headers={"Retry-After": "30"})],
     "XSIAM is throttling XQL queries (HTTP 429); try again in 30 s."),
    ([_started(), httpx.Response(500, json={"reply": {"err_code": 500, "err_msg": "bad query id"}})],
     "XSIAM refused the XQL query (HTTP 500): 500: bad query id. The query was started and may still be running on "
     "the tenant."),
    ([_started(), httpx.Response(429)],
     "XSIAM is throttling XQL queries (HTTP 429); try again later. The query was started and may still be running "
     "on the tenant."),
])
def test_each_failure_says_what_went_wrong_without_the_key(responses, message):
    client, _, _ = _client(*responses)

    with pytest.raises(HuntingError) as raised:
        client.run(QUERY, lookback_hours=1, timeout_seconds=60)

    assert str(raised.value) == message
    assert KEY not in str(raised.value)


def test_a_saved_xsiam_query_runs_through_the_tool_and_is_recorded(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/encoded_powershell", json=XSIAM)
    client, seen, _ = _client(_started(), _success(
        {"agent_hostname": "ws-1", "action_process_image_command_line": "powershell -enc AAAA"}))
    registry = build_registry(sessionmaker(db_session.get_bind()), test_settings, hunting={"xsiam": client})

    output = _run(registry, "encoded_powershell")

    assert json.loads(seen[0].content)["request_data"]["query"] == XSIAM["query"] + "\n| limit 201"
    assert output == {
        "query": "encoded_powershell", "version": 1, "platform": "xsiam", "lookback_hours": 24,
        "columns": [{"name": "agent_hostname", "type": "string"},
                    {"name": "action_process_image_command_line", "type": "string"}],
        "rows": [{"agent_hostname": "ws-1", "action_process_image_command_line": "powershell -enc AAAA"}],
        "row_count": 1, "truncated": False, "columns_truncated": False, "inputs": {},
        "untrusted": True}
    db_session.expire_all()
    call = db_session.scalars(select(HuntingQueryCall)).one()
    assert (call.platform, call.kind, call.query_name, call.query_version, call.status, call.row_count) == (
        "xsiam", "hunting_query", "encoded_powershell", 1, "succeeded", 1)


def test_a_failed_xsiam_query_is_the_steps_error_and_counts(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/encoded_powershell", json=XSIAM)
    client, _, _ = _client(_started(), _status("FAIL", error="Unknown field: nope"))
    registry = build_registry(sessionmaker(db_session.get_bind()), test_settings, hunting={"xsiam": client})

    with pytest.raises(ToolError, match="XSIAM could not run the query: Unknown field: nope"):
        _run(registry, "encoded_powershell")

    db_session.expire_all()
    assert db_session.scalars(select(HuntingQueryCall.status)).all() == ["failed"]


def test_the_platform_counting_more_makes_the_output_truncated(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/encoded_powershell", json=XSIAM)
    client = FakeHuntingClient(HuntingResult(rows=[{"agent_hostname": "ws-1"}], more=True))
    registry = build_registry(sessionmaker(db_session.get_bind()), test_settings, hunting={"xsiam": client})

    output = _run(registry, "encoded_powershell")

    assert (output["row_count"], output["truncated"]) == (1, True)


# The fake security API's XQL endpoints (assistant authoring increment 7.6.4). Counted by hand from
# stand_ins/xsiam_events.py: ten events 1, 2, 3, 5, 8, 12, 20, 30, 50 and 100 hours before its clock, newest first;
# the first three on ws-fin-07.

def _fake(key=security_api.XSIAM_KEY) -> tuple[XsiamClient, Clock]:
    clock = Clock()
    return XsiamClient(url="http://security-api:8100", key_id=security_api.XSIAM_KEY_ID, key=key,
                       http_client=TestClient(fake_security_api), clock=clock, sleep=clock.sleep), clock


@pytest.mark.parametrize(("hours", "limit", "hosts", "more"), [
    (24, 201, ["ws-fin-07"] * 3 + ["srv-app-02", "ws-hr-11", "ws-hr-11", "srv-app-02"], False),
    (4, 201, ["ws-fin-07"] * 3, False),
    (200, 2, ["ws-fin-07", "ws-fin-07"], False),
])
def test_the_fake_answers_xql_as_counted_by_hand(hours, limit, hosts, more):
    client, clock = _fake()

    result = client.run(f"dataset = xdr_data // all of it\n| limit {limit}", lookback_hours=hours, timeout_seconds=60)

    assert [row["agent_hostname"] for row in result.rows] == hosts
    assert (result.more, clock.slept) == (more, [1.0])  # one PENDING first
    assert result.columns[0] == {"name": "_time", "type": "number"}


@pytest.mark.parametrize(("query", "message"), [
    ("dataset = xdr_data // fake: refuse", "XSIAM could not run the query: fake: ERR_XQL_SYNTAX; "
                                           "validation_message: Syntax error at 'fake' (fake)"),
    ("dataset = okta_sso_raw", "XSIAM could not run the query: Dataset okta_sso_raw does not exist (the fake knows "
                               "xdr_data)"),
    ("dataset = xdr_data // fake: throttle", "XSIAM is throttling XQL queries (HTTP 429); try again in 30 s."),
    ("dataset = xdr_data // fake: parallel", "XSIAM is already running as many queries as it allows (HTTP 500); "
                                             "try again later."),
    ("dataset = xdr_data // fake: slow", "XSIAM had not finished the query after 60 s (HUNTING_TIMEOUT_SECONDS). It "
                                         "may still be running on the tenant and using its quota; no cancel is sent."),
])
def test_the_fakes_markers_fail_a_query_as_xsiam_would(query, message):
    client, _ = _fake()

    with pytest.raises(HuntingError) as raised:
        client.run(query, lookback_hours=24, timeout_seconds=60)

    assert str(raised.value) == message


def test_the_fake_refuses_a_wrong_key_and_a_body_it_does_not_understand():
    client, _ = _fake(key="wrong")
    with pytest.raises(HuntingError, match="refused the API key .HTTP 401."):
        client.run("dataset = xdr_data", lookback_hours=1, timeout_seconds=60)

    signed, _ = _fake()
    odd = TestClient(fake_security_api).post("/public_api/v1/xql/start_xql_query", headers=signed._headers(), json={
        "request_data": {"query": "dataset = xdr_data", "timeframe": {"from": 0, "to": 1}}})
    assert odd.status_code == 400


@pytest.mark.parametrize("path", sorted((CORPUS / "accepted").glob("*.xql")), ids=lambda path: path.stem)
def test_every_accepted_corpus_query_reaches_success_on_the_fake(path):
    """The plumbing only: the fake evaluates no XQL."""
    client, _ = _fake()

    result = client.run(path.read_text(encoding="utf-8").rstrip() + "\n| limit 201", lookback_hours=24,
                        timeout_seconds=60)

    assert len(result.rows) == 7


WORKFLOW = {"name": "Encoded PowerShell", "inputs": [], "limits": {"token_budget": 1000},
            "steps": [{"id": "hunt", "type": "tool", "tool": "encoded_powershell", "input": {}}]}


def test_a_workflow_runs_a_saved_xql_query_on_the_fake_through_the_worker(db_client, db_session, monkeypatch,
                                                                          test_settings):
    assert db_client.put("/api/hunting-queries/encoded_powershell", json=XSIAM).status_code == 201
    assert db_client.put("/api/workflows/encoded-powershell", json=WORKFLOW).status_code == 201
    queued = db_client.post("/api/workflows/encoded-powershell/runs", json={"input": {}})
    client, _ = _fake()
    monkeypatch.setattr(worker, "build_hunting_clients", lambda settings: {"xsiam": client})

    run_worker_once(monkeypatch, test_settings)

    run = db_client.get(f"/api/workflow-runs/{queued.json()['id']}").json()
    assert (run["status"], run["error"]) == ("succeeded", None)
    output = run["steps"][0]["output"]
    assert (output["platform"], output["row_count"], output["truncated"], output["untrusted"]) == (
        "xsiam", 7, False, True)
    assert output["rows"][0]["action_process_image_command_line"] == "powershell.exe -nop -w hidden -enc SQBFAFgA"
    call = db_session.scalars(select(HuntingQueryCall)).one()
    assert (call.platform, call.kind, call.query_name, call.query_version, call.status, call.row_count) == (
        "xsiam", "hunting_query", "encoded_powershell", 1, "succeeded", 7)


def test_a_smaller_limit_on_the_fake_says_truncated(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/encoded_powershell", json={**XSIAM, "limit": 3})
    client, _ = _fake()

    output = _run(build_registry(sessionmaker(db_session.get_bind()), test_settings, hunting={"xsiam": client}),
                  "encoded_powershell")

    assert (output["row_count"], output["truncated"]) == (3, True)  # four came back for `| limit 4`


def test_a_refused_query_on_the_fake_counts_and_the_days_cap_still_applies(db_client, db_session, test_settings):
    db_client.put("/api/hunting-queries/encoded_powershell", json={
        **XSIAM, "query": XSIAM["query"] + " // fake: refuse"})
    client, _ = _fake()
    settings = test_settings.model_copy(update={"hunting_max_calls_per_day": 1})
    registry = build_registry(sessionmaker(db_session.get_bind()), settings, hunting={"xsiam": client})

    with pytest.raises(ToolError, match="XSIAM could not run the query"):
        _run(registry, "encoded_powershell")
    with pytest.raises(ToolError, match="used up"):
        _run(registry, "encoded_powershell")

    db_session.expire_all()
    assert db_session.scalars(select(HuntingQueryCall.status).order_by(HuntingQueryCall.id)).all() == [
        "failed", "refused"]
