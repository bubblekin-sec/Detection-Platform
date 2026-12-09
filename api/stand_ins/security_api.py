"""A fake security platform API for local work: Entra's client-credentials sign-in, Graph's runHuntingQuery over the
synthetic Defender XDR tables in defender_data.py (assistant authoring decision 25), whose clock stands still at
defender_data.NOW (2026-12-01 12:00 UTC), and Graph's alerts_v2 over the synthetic alerts in defender_alerts.py,
dated from `alerts_clock` (the wall clock unless a test pins it), and Graph's beta detectionRules over the synthetic
rules in defender_rules.py, all in the shapes app/hunting/defender.py speaks; and Cortex XSIAM's
get_alerts_multi_events over the synthetic alerts in xsiam_data.py (also dated from `alerts_clock`) and its
correlations/get over the synthetic rules in xsiam_rules.py, and its XQL start_xql_query and get_query_results over
the synthetic `xdr_data` in xsiam_events.py (whose clock is defender_data.NOW too), signed with an advanced API key as
app/hunting/xsiam.py signs it.

Run it from api/ with `uv run uvicorn stand_ins.security_api:app --port 8100`, or in compose with
`docker compose --profile hunting up -d --wait kusto security-api`, and point the worker at it with the
HUNTING_DEFENDER_* and HUNTING_XSIAM_* values in api/.env.example.

XQL is never evaluated: the first poll of a query answers PENDING, the next SUCCESS with the `xdr_data` rows inside
its `relativeTime`, newest first, cut by the final `| limit N`; a query on any other dataset FAILs. Comments make it
behave otherwise: `// fake: refuse` (FAIL), `// fake: throttle` (HTTP 429 to the start), `// fake: parallel` (the
parallel-queries error) and `// fake: slow` (PENDING for ever).

With FAKE_SECURITY_KUSTO_URL (the Kusto emulator; compose sets it) a query runs there for real, over the synthetic
tables, which it loads on first use (every catalog table is created; those without synthetic rows are empty) and
again if the emulator has lost them (it keeps them in memory, so a restart empties it). The request's Timespan is
applied by shadowing each table whose rows reach back further with a `let` of the same name filtered by Timestamp,
all on the query's first line so error positions keep their line numbers. Where that happens `union withsource=`
names the operand `union_argN`, not the table as Defender would; a table every row of which is inside the Timespan
is left alone. Without the emulator it answers with the rows of the table the last statement starts with, inside the
Timespan, cut by the final `| take N`, and evaluates nothing else.

Two comments in a query make it fail as Graph does: `// fake: throttle` (HTTP 429) and `// fake: refuse` (HTTP 400).

alerts_v2 understands only the `$filter` the client builds (a `createdDateTime ge` time, then optional `status` and
`severity` groups of `eq ... or ...` over the values the client knows), `$top` and `$skip`; anything else is a 400
saying so, so a change to the client's request shows up here. That pins the client's shape, not what Graph accepts.
More alerts than `$top` add an `@odata.nextLink` (with `$skip`), which the client never follows. detectionRules
takes `$top` and `$skip` the same way, and only `$orderby=lastModifiedDateTime desc` beside them. The XSIAM
endpoints check the key's hash and that its timestamp is within five minutes, and understand only the body the
client builds: for alerts a `creation_time` `gte` filter, an optional `severity` `in` filter, `search_from` 0,
`search_to` up to 100, newest first; for correlation rules no filter, `search_from` 0, `search_to` up to 100 and
`extended_view` false; for XQL a query and a `relativeTime`, then the query id with `pending_flag` true and `format`
json.
VirusTotal's API v3 lookups (`GET /api/v3/{files,domains,ip_addresses,urls}/{id}`, the key in `x-apikey`) answer
from the synthetic objects in virustotal_data.py: 401 WrongCredentialsError for a wrong key, 404 NotFoundError for
anything unknown, 429 QuotaExceededError for throttle.example.net and 500 for broken.example.net. Any other method is
405, so a client that ever submitted something would fail here. Point the worker at it with VIRUSTOTAL_URL and
VIRUSTOTAL_API_KEY as in api/.env.example.
Not part of the application or its image.
"""

import hashlib
import os
import re
import secrets
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from urllib.parse import parse_qs

import httpx
from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

from stand_ins import (defender_alerts, defender_data, defender_rules, virustotal_data, xsiam_data, xsiam_events,
                       xsiam_rules)
from stand_ins.kusto import DATABASE, Kusto, KustoError

CLIENT_ID = os.environ.get("FAKE_SECURITY_CLIENT_ID", "local-hunting-client")
CLIENT_SECRET = os.environ.get("FAKE_SECURITY_CLIENT_SECRET", "local-hunting-secret")
KUSTO_URL = os.environ.get("FAKE_SECURITY_KUSTO_URL", "")
XSIAM_KEY_ID = os.environ.get("FAKE_SECURITY_XSIAM_KEY_ID", "7")
XSIAM_KEY = os.environ.get("FAKE_SECURITY_XSIAM_KEY", "local-xsiam-key")
VIRUSTOTAL_KEY = os.environ.get("FAKE_SECURITY_VIRUSTOTAL_KEY", "local-virustotal-key")
TOKEN_SECONDS = 3600
GRAPH_TYPES = {"datetime": "DateTime", "string": "String", "long": "Int64", "int": "Int32", "bool": "Boolean",
               "boolean": "Boolean", "dynamic": "Object", "real": "Double", "double": "Double", "timespan": "TimeSpan",
               "guid": "Guid"}

app = FastAPI(title="Fake security platform API", docs_url=None, redoc_url=None)
_tokens: dict[str, float] = {}  # access token -> monotonic expiry
_loaded: set[str] = set()  # emulator URLs the synthetic tables were loaded into
_load_lock = threading.Lock()
_emulators: dict[str, Kusto] = {}  # one client per emulator URL
alerts_clock: Callable[[], datetime] = lambda: datetime.now(UTC)  # noqa: E731 - a test replaces it
wall_clock: Callable[[], float] = time.time  # what an XSIAM key's timestamp is checked against; a test replaces it


def _signed_in(authorization: str | None) -> bool:
    return _tokens.get((authorization or "").removeprefix("Bearer "), 0) >= time.monotonic()


def _error(status: int, code: str, message: str, **headers: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status, headers=headers)


@app.post("/{tenant}/oauth2/v2.0/token")
async def token(tenant: str, request: Request) -> JSONResponse:
    form = {key: values[0] for key, values in parse_qs((await request.body()).decode()).items()}
    grant_type, client_id = form.get("grant_type", ""), form.get("client_id", "")
    client_secret, scope = form.get("client_secret", ""), form.get("scope", "")
    if grant_type != "client_credentials" or not scope.endswith("/.default"):
        return JSONResponse({"error": "invalid_request", "error_codes": [900144]}, status_code=400)
    if not (secrets.compare_digest(client_id, CLIENT_ID) and secrets.compare_digest(client_secret, CLIENT_SECRET)):
        return JSONResponse({"error": "invalid_client", "error_codes": [7000215]}, status_code=401)
    issued = secrets.token_urlsafe(32)
    _tokens[issued] = time.monotonic() + TOKEN_SECONDS
    return JSONResponse({"token_type": "Bearer", "expires_in": TOKEN_SECONDS, "access_token": issued})


_DURATION = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?)?")
_TAKE = re.compile(r"\|\s*take\s+(\d+)\s*$")


@app.post("/v1.0/security/runHuntingQuery")
def run_hunting_query(body: dict[str, Any], authorization: Annotated[str | None, Header()] = None) -> JSONResponse:
    if not _signed_in(authorization):
        return _error(401, "InvalidAuthenticationToken", "Access token is empty or invalid.")
    query, timespan = body.get("Query"), body.get("Timespan", "P30D")
    duration = _DURATION.fullmatch(timespan) if isinstance(timespan, str) else None
    if not isinstance(query, str) or not query.strip() or duration is None or not any(duration.groups()):
        return _error(400, "BadRequest", "Query is required and Timespan must be an ISO 8601 duration.")
    if "// fake: throttle" in query:
        return _error(429, "TooManyRequests", "Hunting query quota reached (fake).", **{"Retry-After": "30"})
    if "// fake: refuse" in query:
        return _error(400, "BadRequest", "Query could not be parsed at 'fake' on line [1,0] (fake).")
    days, hours, minutes = (int(part or 0) for part in duration.groups())
    since = defender_data.NOW - timedelta(days=days, hours=hours, minutes=minutes)
    if KUSTO_URL:
        return _on_emulator(_emulators.setdefault(KUSTO_URL, Kusto(KUSTO_URL)), query, since)
    return _canned(query, since)


_STATUS = "(?:new|inProgress|resolved)"
_SEVERITY = "(?:informational|low|medium|high)"
_ALERT_FILTER = re.compile(r"createdDateTime ge (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)"
                           rf"(?: and \((status eq '{_STATUS}'(?: or status eq '{_STATUS}')*)\))?"
                           rf"(?: and \((severity eq '{_SEVERITY}'(?: or severity eq '{_SEVERITY}')*)\))?")
_COUNT = re.compile(r"[1-9]\d{0,5}")


@app.get("/v1.0/security/alerts_v2")
def list_alerts(request: Request, authorization: Annotated[str | None, Header()] = None) -> JSONResponse:
    if not _signed_in(authorization):
        return _error(401, "InvalidAuthenticationToken", "Access token is empty or invalid.")
    params = request.query_params
    unknown = sorted(set(params) - {"$filter", "$top", "$skip"})
    match = _ALERT_FILTER.fullmatch(params.get("$filter", ""))
    top, skip = params.get("$top", ""), params.get("$skip", "0")
    if unknown or match is None or not _COUNT.fullmatch(top) or not (skip == "0" or _COUNT.fullmatch(skip)):
        return _error(400, "BadRequest", "The fake understands only the $filter, $top and $skip the client sends "
                                         f"(unknown parameters: {', '.join(unknown) or 'none'}).")
    since = datetime.strptime(match.group(1), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    statuses = set(re.findall(r"'(\w+)'", match.group(2) or ""))
    severities = set(re.findall(r"'(\w+)'", match.group(3) or ""))
    chosen = [alert for alert in defender_alerts.alerts(alerts_clock())
              if datetime.strptime(alert["createdDateTime"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC) >= since
              and (not statuses or alert["status"] in statuses)
              and (not severities or alert["severity"] in severities)]
    return _paged(request, chosen, int(top), int(skip))


@app.get("/beta/security/rules/detectionRules")
def list_detection_rules(request: Request, authorization: Annotated[str | None, Header()] = None) -> JSONResponse:
    if not _signed_in(authorization):
        return _error(401, "InvalidAuthenticationToken", "Access token is empty or invalid.")
    params = request.query_params
    unknown = sorted(set(params) - {"$orderby", "$top", "$skip"})
    top, skip = params.get("$top", ""), params.get("$skip", "0")
    if (unknown or params.get("$orderby") != "lastModifiedDateTime desc" or not _COUNT.fullmatch(top)
            or not (skip == "0" or _COUNT.fullmatch(skip))):
        return _error(400, "BadRequest", "The fake understands only the $orderby, $top and $skip the client sends "
                                         f"(unknown parameters: {', '.join(unknown) or 'none'}).")
    newest = sorted(defender_rules.rules(), key=lambda rule: rule["lastModifiedDateTime"], reverse=True)
    return _paged(request, newest, int(top), int(skip))


def _paged(request: Request, items: list[dict[str, Any]], top: int, skip: int) -> JSONResponse:
    body: dict[str, Any] = {"@odata.context": "fake", "value": items[skip:skip + top]}
    if len(items) > skip + top:
        body["@odata.nextLink"] = str(request.url.include_query_params(**{"$skip": str(skip + top)}))
    return JSONResponse(body)


def run_on_emulator(kusto: Kusto, query: str, since: datetime) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """The query over the synthetic tables as of defender_data.NOW, inside the Timespan that starts at `since`.
    Raises KustoError. Loads the tables into this emulator the first time, and again if it has lost them."""
    tables = defender_data.tables()
    _load(kusto, tables)
    shadows = "".join(
        f'let {name} = database("{DATABASE}").{name} | where Timestamp > datetime({since:%Y-%m-%dT%H:%M:%SZ}); '
        for name, rows in tables.items() if rows and defender_data.oldest(rows) <= since)
    try:
        return kusto.query(shadows + query, now=defender_data.NOW)
    except KustoError as error:
        if not any(f"named '{name}'" in str(error) for name in tables):
            raise
        _loaded.discard(kusto.url)  # a table the fake loaded is gone: the emulator restarted
        _load(kusto, tables)
        return kusto.query(shadows + query, now=defender_data.NOW)


def _load(kusto: Kusto, tables: dict[str, list[dict[str, Any]]]) -> None:
    with _load_lock:
        if kusto.url not in _loaded:
            every = {name: tables.get(name, []) for name in defender_data.CATALOG}
            kusto.load(every, {name: defender_data.schema(name) for name in every})
            _loaded.add(kusto.url)


def _on_emulator(kusto: Kusto, query: str, since: datetime) -> JSONResponse:
    try:
        columns, rows = run_on_emulator(kusto, query, since)
    except KustoError as error:
        return _error(400, "BadRequest", str(error)[:1000])
    except httpx.HTTPError as error:
        return _error(503, "ServiceUnavailable", f"The Kusto emulator can't be reached ({type(error).__name__}).")
    schema = [{"name": column["name"], "type": GRAPH_TYPES.get(column["type"].lower(), column["type"])}
              for column in columns]
    return JSONResponse({"@odata.context": "fake", "schema": schema, "results": rows})


def _canned(query: str, since: datetime) -> JSONResponse:
    code = re.sub(r"//[^\n]*", "", query)
    head = re.match(r"\s*([A-Za-z_]\w*)", code.split(";")[-1])
    tables = defender_data.tables()
    if head is None or head.group(1) not in tables:
        name = head.group(1) if head else ""
        return _error(400, "BadRequest", f"Failed to resolve table expression named '{name}' (the fake knows "
                                         f"{', '.join(tables)}).")
    table = head.group(1)
    rows = [row for row in tables[table] if row["Timestamp"] > since]
    take = _TAKE.search(code.rstrip())
    if take:
        rows = rows[: int(take.group(1))]
    columns = defender_data.schema(table)
    schema = [{"name": name, "type": GRAPH_TYPES[kind]} for name, kind in columns]
    results = [{name: _json_value(row.get(name)) for name, _ in columns} for row in rows]
    return JSONResponse({"@odata.context": "fake", "schema": schema, "results": results})


def _json_value(value: Any) -> Any:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ") if isinstance(value, datetime) else value


_XSIAM_SEVERITIES = {"informational", "low", "medium", "high", "critical"}


def _integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _xsiam_error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"reply": {"err_code": status, "err_msg": message, "err_extra": None}}, status_code=status)


def _xsiam_signed(request: Request) -> bool:
    headers = request.headers
    nonce, timestamp = headers.get("x-xdr-nonce", ""), headers.get("x-xdr-timestamp", "")
    expected = hashlib.sha256(f"{XSIAM_KEY}{nonce}{timestamp}".encode()).hexdigest()
    return (secrets.compare_digest(headers.get("x-xdr-auth-id", ""), XSIAM_KEY_ID)
            and re.fullmatch(r"[A-Za-z0-9]{64}", nonce) is not None
            and re.fullmatch(r"[0-9]{1,16}", timestamp) is not None
            and abs(int(timestamp) / 1000 - wall_clock()) <= 300
            and secrets.compare_digest(headers.get("Authorization", ""), expected))


@app.post("/public_api/v2/alerts/get_alerts_multi_events")
def xsiam_alerts(body: dict[str, Any], request: Request) -> JSONResponse:
    if not _xsiam_signed(request):
        return _xsiam_error(401, "Public API request unauthorized")
    data = body.get("request_data")
    understood = (isinstance(data, dict) and set(data) == {"filters", "search_from", "search_to", "sort"}
                  and data["search_from"] == 0 and _integer(data["search_to"]) and 1 <= data["search_to"] <= 100
                  and data["sort"] == {"field": "creation_time", "keyword": "desc"}
                  and isinstance(data["filters"], list))
    filters = data["filters"] if understood else []
    since = filters[0].get("value") if filters and isinstance(filters[0], dict) else None
    understood = (understood and 1 <= len(filters) <= 2 and _integer(since)
                  and filters[0] == {"field": "creation_time", "operator": "gte", "value": since})
    severities: set[str] = set(_XSIAM_SEVERITIES)
    if understood and len(filters) == 2:
        given = filters[1]
        understood = (isinstance(given, dict) and set(given) == {"field", "operator", "value"}
                      and given["field"] == "severity" and given["operator"] == "in"
                      and isinstance(given["value"], list) and bool(given["value"])
                      and set(given["value"]) <= _XSIAM_SEVERITIES)
        severities = set(given["value"]) if understood else severities
    if not understood:
        return _xsiam_error(400, "The fake understands only the request body the client builds.")
    chosen = [alert for alert in xsiam_data.alerts(alerts_clock())
              if alert["detection_timestamp"] >= since and alert["severity"] in severities]
    page = chosen[: data["search_to"]]
    return JSONResponse({"reply": {"total_count": len(chosen), "result_count": len(page), "alerts": page}})


@app.post("/public_api/v1/correlations/get")
def xsiam_correlation_rules(body: dict[str, Any], request: Request) -> JSONResponse:
    if not _xsiam_signed(request):
        return _xsiam_error(401, "Public API request unauthorized")
    data = body.get("request_data")
    if not (set(body) == {"request_data"} and isinstance(data, dict)
            and set(data) == {"filters", "search_from", "search_to", "extended_view"}
            and data["filters"] == [] and _integer(data["search_from"]) and data["search_from"] == 0
            and _integer(data["search_to"]) and 1 <= data["search_to"] <= 100 and data["extended_view"] is False):
        return _xsiam_error(400, "The fake understands only the request body the client builds.")
    every = xsiam_rules.rules()
    # Top-level, as the XSOAR integration's tests mock it; alerts come under `reply`
    return JSONResponse({"objects_count": len(every), "objects": every[: data["search_to"]]})


_xql_queries: dict[str, dict[str, Any]] = {}  # query id -> its text, the oldest _time it reads and its polls so far
_xql_lock = threading.Lock()
_XQL_HEAD = re.compile(r"\s*dataset\s*(?:=\s*(\w+)|in\s*\(\s*(\w+))", re.IGNORECASE)
_XQL_LIMIT = re.compile(r"\|\s*limit\s+(\d+)\s*$", re.IGNORECASE)


@app.post("/public_api/v1/xql/start_xql_query")
def xql_start(body: dict[str, Any], request: Request) -> JSONResponse:
    if not _xsiam_signed(request):
        return _xsiam_error(401, "Public API request unauthorized")
    data = body.get("request_data")
    timeframe = data.get("timeframe") if isinstance(data, dict) else None
    if not (set(body) == {"request_data"} and isinstance(data, dict) and set(data) == {"query", "timeframe"}
            and isinstance(data["query"], str) and data["query"].strip() and isinstance(timeframe, dict)
            and set(timeframe) == {"relativeTime"} and _integer(timeframe["relativeTime"])
            and timeframe["relativeTime"] > 0):
        return _xsiam_error(400, "The fake understands only the request body the client builds.")
    query = data["query"]
    if "// fake: throttle" in query:
        return JSONResponse({"reply": {"err_code": 429, "err_msg": "Too many requests (fake)"}}, status_code=429,
                            headers={"Retry-After": "30"})
    if "// fake: parallel" in query:
        return _xsiam_error(500, "Reached max allowed amount of parallel running queries (fake)")
    since = int(defender_data.NOW.timestamp() * 1000) - timeframe["relativeTime"]
    with _xql_lock:
        query_id = f"fake-{len(_xql_queries) + 1}-{secrets.token_hex(4)}"
        _xql_queries[query_id] = {"query": query, "since": since, "polls": 0}
    return JSONResponse({"reply": query_id})


@app.post("/public_api/v1/xql/get_query_results")
def xql_results(body: dict[str, Any], request: Request) -> JSONResponse:
    if not _xsiam_signed(request):
        return _xsiam_error(401, "Public API request unauthorized")
    data = body.get("request_data")
    if not (set(body) == {"request_data"} and isinstance(data, dict)
            and set(data) == {"query_id", "pending_flag", "format"} and isinstance(data["query_id"], str)
            and data["pending_flag"] is True and data["format"] == "json"):
        return _xsiam_error(400, "The fake understands only the request body the client builds.")
    with _xql_lock:
        entry = _xql_queries.get(data["query_id"])
        if entry is not None:
            entry["polls"] += 1
    if entry is None:
        return _xsiam_error(500, "Unknown query id (fake)")
    query = entry["query"]
    if entry["polls"] == 1 or "// fake: slow" in query:
        return JSONResponse({"reply": {"status": "PENDING"}})
    with _xql_lock:
        _xql_queries.pop(data["query_id"], None)  # finished: nothing more to answer
    if "// fake: refuse" in query:
        return _xql_failed({"fake": "ERR_XQL_SYNTAX", "validation_message": "Syntax error at 'fake' (fake)"})
    code = re.sub(r"//[^\n]*", "", query)
    head = _XQL_HEAD.match(code)
    dataset = (head.group(1) or head.group(2)) if head else ""
    if dataset != "xdr_data":
        return _xql_failed(f"Dataset {dataset or '(none)'} does not exist (the fake knows xdr_data)")
    rows = [row for row in xsiam_events.rows() if row["_time"] >= entry["since"]]
    limit = _XQL_LIMIT.search(code.rstrip())
    if limit:
        rows = rows[: int(limit.group(1))]
    return JSONResponse({"reply": {"status": "SUCCESS", "number_of_results": len(rows),
                                   "query_cost": {data["query_id"]: 0.001}, "remaining_quota": 1000.0,
                                   "results": {"data": rows}}})


def _xql_failed(error: Any) -> JSONResponse:
    return JSONResponse({"reply": {"status": "FAIL", "error": error, "number_of_results": 0}})


@app.api_route("/api/v3/{collection}/{key}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def virustotal_lookup(collection: str, key: str, request: Request) -> JSONResponse:
    if request.method != "GET":
        return _error(405, "MethodNotAllowedError", "The fake answers lookups (GET) only.")
    if not secrets.compare_digest(request.headers.get("x-apikey", ""), VIRUSTOTAL_KEY):
        return _error(401, "WrongCredentialsError", "Wrong API key")
    if collection == "domains" and key == virustotal_data.THROTTLED:
        return _error(429, "QuotaExceededError", "Quota exceeded")
    if collection == "domains" and key == virustotal_data.BROKEN:
        return JSONResponse({"error": {"code": "TransientError", "message": "Try again"}}, status_code=500)
    attributes = virustotal_data.lookup(collection, key)
    if attributes is None:
        return _error(404, "NotFoundError", f"{key} not found")
    kinds = {"files": "file", "domains": "domain", "ip_addresses": "ip_address", "urls": "url"}
    return JSONResponse({"data": {"id": key, "type": kinds[collection], "attributes": attributes,
                                  "links": {"self": str(request.url)}}})
