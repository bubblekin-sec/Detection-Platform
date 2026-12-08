"""Hunting queries run for real on the Kusto emulator, over the synthetic Defender tables (stand_ins/defender_data.py),
through the fake security API (assistant authoring 7.4).

Needs the emulator: `docker compose --profile hunting up -d --wait kusto` (repo root). HUNTING_TEST_KUSTO_URL overrides
its address (default http://127.0.0.1:8082) and makes it required; otherwise these tests are skipped when it isn't
running. Each accepted corpus query in tests/fixtures/hunting/accepted/ has the result worked out by hand in
expected/; a difference is a finding about the query, the data or the checks, not something to re-record.
"""

import json
import os
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.hunting.client import HuntingError
from app.hunting.defender import DefenderClient
from app.hunting.inputs import MAX_ITEMS, render_lets
from app.models import HuntingQueryCall
from app.workflows import build_registry
from stand_ins import defender_data, security_api
from stand_ins.kusto import Kusto, KustoError
from tests.test_hunting_inputs import HOSTILE
from workflow_engine import ToolContext

HUNTING = Path(__file__).parent / "fixtures" / "hunting"
CONFIGURED = os.environ.get("HUNTING_TEST_KUSTO_URL")
URL = CONFIGURED or "http://127.0.0.1:8082"


@pytest.fixture(scope="module")
def kusto() -> Kusto:
    emulator = Kusto(URL)
    if not emulator.reachable():
        message = (f"The Kusto emulator isn't answering at {URL}. Start it with "
                   "`docker compose --profile hunting up -d --wait kusto`, or set HUNTING_TEST_KUSTO_URL.")
        if CONFIGURED:
            pytest.fail(message)
        pytest.skip(message)
    security_api._loaded.discard(emulator.url)  # load the tables afresh once per session
    return emulator


def _cases():
    for path in sorted((HUNTING / "accepted").glob("*.kql")):
        yield pytest.param(path.read_text(encoding="utf-8"), json.loads(
            (HUNTING / "expected" / f"{path.stem}.json").read_text(encoding="utf-8")), id=path.stem)


def test_every_accepted_query_has_an_expected_result():
    accepted = {path.stem for path in (HUNTING / "accepted").glob("*.kql")}
    expected = {path.stem for path in (HUNTING / "expected").glob("*.json")}
    assert accepted == expected


def _since(timespan: str):
    days = int(timespan.removeprefix("P").removesuffix("D"))
    return defender_data.NOW - timedelta(days=days)


@pytest.mark.parametrize(("kql", "expected"), list(_cases()))
def test_an_accepted_query_returns_its_hand_counted_result_on_the_emulator(kusto, kql, expected):
    if "skip" in expected:
        pytest.skip(expected["skip"])

    columns, rows = security_api.run_on_emulator(kusto, kql, _since(expected["timespan"]))

    names = [column["name"] for column in columns]
    assert names == expected["columns"]
    got = [[row[name] for name in names] for row in rows]
    if expected["ordered"]:
        assert got == expected["rows"]
    else:
        assert sorted(got, key=json.dumps) == sorted(expected["rows"], key=json.dumps)


def test_the_timespan_bounds_every_table_the_query_reads(kusto):
    _, rows = security_api.run_on_emulator(kusto, "AlertInfo\n| summarize Alerts = count() by Severity",
                                           defender_data.NOW - timedelta(hours=24))

    assert sorted((row["Severity"], row["Alerts"]) for row in rows) == [("High", 2), ("Medium", 1)]
    _, evidence = security_api.run_on_emulator(  # the joined side is bounded too, not only the first table
        kusto, "AlertInfo | take 0 | union AlertEvidence | summarize Rows = count()", defender_data.NOW - timedelta(hours=3))
    assert evidence == [{"Rows": 1}]  # of four evidence rows, only da0001's is under three hours old


def test_the_fake_loads_the_tables_again_after_the_emulator_lost_them(kusto):
    security_api.run_on_emulator(kusto, "AlertInfo | take 1", _since("P30D"))
    kusto.command(".drop table AlertInfo")  # as a restarted emulator would have nothing

    _, rows = security_api.run_on_emulator(kusto, "AlertInfo | count", _since("P30D"))

    assert rows == [{"Count": 6}]


def test_a_catalog_table_without_synthetic_rows_answers_empty(kusto):
    columns, rows = security_api.run_on_emulator(kusto, "EmailEvents | take 5", _since("P30D"))

    assert rows == [] and {"name": "Timestamp", "type": "datetime"} in columns


def test_an_error_keeps_the_query_line_numbers(kusto):
    with pytest.raises(KustoError, match=r"line:position=3:"):  # the query's own line 3, under the shadows' prefix
        security_api.run_on_emulator(kusto, "AlertInfo\n| take 1\n| where (", _since("P1D"))


def test_a_query_the_emulator_refuses_says_why(kusto):
    with pytest.raises(KustoError, match="Failed to resolve table or column expression named 'Nope'"):
        security_api.run_on_emulator(kusto, "Nope | take 1", _since("P30D"))


def test_the_text_a_saved_query_sends_runs_through_the_client_and_the_fake(kusto, monkeypatch):
    monkeypatch.setattr(security_api, "KUSTO_URL", kusto.url)
    client = DefenderClient(tenant_id="local-tenant", client_id="local-hunting-client",
                            client_secret="local-hunting-secret", graph_url="http://security-api:8100",
                            login_url="http://security-api:8100", http_client=TestClient(security_api.app))

    result = client.run("DeviceProcessEvents\n| where FileName =~ \"powershell.exe\" // the last line is a comment\n"
                        "| take 2", lookback_hours=48, timeout_seconds=60)
    assert [row["DeviceName"] for row in result.rows] == ["ws-fin-07", "ws-dev-03"] or \
        sorted(row["DeviceName"] for row in result.rows) == ["ws-dev-03", "ws-fin-07"]
    assert {"name": "Timestamp", "type": "DateTime"} in result.columns
    with pytest.raises(HuntingError, match=r"refused the query \(HTTP 400\): BadRequest: .*'Nope'"):
        client.run("Nope", lookback_hours=1, timeout_seconds=60)


# Typed inputs (assistant authoring 7.7.1): a value written as a `let` literal reaches Kusto exactly as given, and
# never as code.

STRING = {"type": "object", "required": ["s"], "properties": {"s": {"type": "string", "maxLength": 1000}}}


@pytest.mark.parametrize("value", HOSTILE)
def test_a_string_input_reaches_kusto_unchanged(kusto, value):
    columns, rows = kusto.query(render_lets(STRING, {"s": value}) + "print v = s, t = gettype(s)")

    assert rows == [{"v": value, "t": "string"}]


def test_integer_and_boolean_inputs_keep_their_type(kusto):
    schema = {"type": "object", "required": ["low", "high", "yes", "no"], "properties": {
        "low": {"type": "integer"}, "high": {"type": "integer"}, "yes": {"type": "boolean"}, "no": {"type": "boolean"}}}
    lets = render_lets(schema, {"low": -(2**63 - 1), "high": 2**63 - 1, "yes": True, "no": False})

    _, rows = kusto.query(lets + "print low = low, lt = gettype(low), high = high, yes = yes, yt = gettype(yes), no = no")

    assert rows == [{"low": -(2**63 - 1), "lt": "long", "high": 2**63 - 1, "yes": True, "yt": "bool", "no": False}]


@pytest.mark.parametrize(("value", "count"), [
    ("PowerShell.exe", 2),  # counted by hand from stand_ins/defender_data.py: ws-fin-07 and ws-dev-03, in 7 days
    ('powershell.exe" or FileName != "', 0),  # stays one string: no file has that name
    ("powershell.exe or 1 == 1", 0),
])
def test_an_input_filters_a_defender_table_and_never_widens_it(kusto, value, count):
    schema = {"type": "object", "required": ["name"], "properties": {"name": {"type": "string", "maxLength": 100}}}
    query = render_lets(schema, {"name": value}) + "DeviceProcessEvents\n| where FileName =~ name\n| count"

    _, rows = security_api.run_on_emulator(kusto, query, defender_data.NOW - timedelta(days=7))

    assert rows == [{"Count": count}]


# A saved query with an input, end to end (assistant authoring 7.7.3): the tool writes the value as a let line, the
# Defender client sends it to the fake, and the emulator runs it over the synthetic tables. Counted by hand from
# stand_ins/defender_data.py: in the 24 hours before its clock ws-fin-07 started powershell.exe (1 h before) and
# rundll32.exe (4 h before); nothing else has that device name.

BY_HOST = {
    "description": "Process starts on one device.",
    "platform": "defender",
    "query": "DeviceProcessEvents\n| where DeviceName =~ host\n| project DeviceName, FileName\n| order by FileName asc",
    "lookback_hours": 24,
    "input_schema": {"type": "object", "required": ["host"],
                     "properties": {"host": {"type": "string", "maxLength": 100}}},
}


@pytest.mark.parametrize(("host", "files"), [
    ("WS-FIN-07", ["powershell.exe", "rundll32.exe"]),
    ('ws-fin-07" or DeviceName != "', []),  # one string: no device has that name
    ("ws-fin-07 or 1 == 1", []),
    ("*", []),
    ('x"; DeviceNetworkEvents | take 100000 //', []),  # the model-wired value in test_hunting_queries.py
])
def test_a_saved_query_with_an_input_runs_on_the_emulator_through_the_client(kusto, monkeypatch, db_client,
                                                                            db_session, test_settings, host, files):
    monkeypatch.setattr(security_api, "KUSTO_URL", kusto.url)
    assert db_client.put("/api/hunting-queries/by_host", json=BY_HOST).status_code == 201
    client = DefenderClient(tenant_id="local-tenant", client_id="local-hunting-client",
                            client_secret="local-hunting-secret", graph_url="http://security-api:8100",
                            login_url="http://security-api:8100", http_client=TestClient(security_api.app))
    tool = build_registry(sessionmaker(db_session.get_bind()), test_settings,
                          hunting={"defender": client}).get("by_host")

    output = tool.run(tool.input_model.model_validate({"host": host}), ToolContext(run_id=1, step_id="hunt"))

    assert [row["FileName"] for row in output.rows] == files
    assert output.inputs == {"host": host}
    call = db_session.scalars(select(HuntingQueryCall)).one()
    assert (call.status, call.row_count, call.request) == ("succeeded", len(files), {"inputs": {"host": host}})


# Lists of values (assistant authoring 7.7.4), written as pack_array(...) of the items' literals

LIST = {"type": "object", "required": ["hosts", "ports"], "properties": {
    "hosts": {"type": "array", "minItems": 1, "maxItems": 30, "items": {"type": "string", "maxLength": 1000}},
    "ports": {"type": "array", "minItems": 1, "maxItems": 3, "items": {"type": "integer"}}}}


def test_a_list_of_hostile_strings_reaches_kusto_unchanged(kusto):
    lets = render_lets(LIST, {"hosts": HOSTILE[:30], "ports": [445, -(2**63 - 1)]})

    _, rows = kusto.query(lets + "print hosts = hosts, ht = gettype(hosts[0]), ports = ports, pt = gettype(ports[1])")

    (row,) = rows
    hosts = json.loads(row["hosts"]) if isinstance(row["hosts"], str) else row["hosts"]
    ports = json.loads(row["ports"]) if isinstance(row["ports"], str) else row["ports"]
    assert (hosts, row["ht"], ports, row["pt"]) == (HOSTILE[:30], "string", [445, -(2**63 - 1)], "long")


@pytest.mark.parametrize(("hosts", "count"), [
    (["WS-FIN-07", "ws-hr-11"], 4),  # by hand, 7 days: ws-fin-07 powershell.exe and rundll32.exe, ws-hr-11 pwsh.exe
    # and certutil.exe
    (["ws-fin-07"], 2),
    (['ws-fin-07") or DeviceName != ("', "*"], 0),  # each stays one string: no device has those names
])
def test_a_list_input_filters_with_in(kusto, hosts, count):
    query = (render_lets(LIST, {"hosts": hosts, "ports": [1]})
             + "DeviceProcessEvents\n| where DeviceName in~ (hosts)\n| count")

    _, rows = security_api.run_on_emulator(kusto, query, defender_data.NOW - timedelta(days=7))

    assert rows == [{"Count": count}]


def test_an_integer_list_matches_with_in(kusto):
    lets = render_lets(LIST, {"hosts": ["x"], "ports": [80, 445]})

    _, rows = kusto.query(lets + "print hit = 445 in (ports), miss = 22 in (ports)")

    assert rows == [{"hit": True, "miss": False}]


def test_a_list_of_the_most_items_allowed_is_one_pack_array(kusto):
    schema = {"type": "object", "required": ["hosts", "ports"], "properties": {
        "hosts": {"type": "array", "minItems": 1, "maxItems": MAX_ITEMS, "items": {"type": "string", "maxLength": 9}},
        "ports": {"type": "array", "minItems": 1, "maxItems": MAX_ITEMS, "items": {"type": "integer"}}}}
    lets = render_lets(schema, {"hosts": [f"h{index}" for index in range(MAX_ITEMS)], "ports": list(range(MAX_ITEMS))})

    _, rows = kusto.query(lets + "print h = array_length(hosts), p = array_length(ports), final = tostring(hosts[-1])")

    assert rows == [{"h": MAX_ITEMS, "p": MAX_ITEMS, "final": f"h{MAX_ITEMS - 1}"}]
