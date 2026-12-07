"""A fake security platform API for local work: Entra's client-credentials sign-in and Graph's runHuntingQuery, in
the shapes app/hunting/defender.py speaks, over the synthetic Defender XDR tables in defender_data.py (assistant
authoring decision 25). Its clock stands still at defender_data.NOW (2026-12-01 12:00 UTC).

Run it from api/ with `uv run uvicorn stand_ins.security_api:app --port 8100`, or in compose with
`docker compose --profile hunting up -d --wait kusto security-api`, and point the worker at it with the
HUNTING_DEFENDER_* values in api/.env.example.

With FAKE_SECURITY_KUSTO_URL (the Kusto emulator; compose sets it) a query runs there for real, over the synthetic
tables, which it loads on first use (every catalog table is created; those without synthetic rows are empty) and
again if the emulator has lost them (it keeps them in memory, so a restart empties it). The request's Timespan is
applied by shadowing each table whose rows reach back further with a `let` of the same name filtered by Timestamp,
all on the query's first line so error positions keep their line numbers. Where that happens `union withsource=`
names the operand `union_argN`, not the table as Defender would; a table every row of which is inside the Timespan
is left alone. Without the emulator it answers with the rows of the table the last statement starts with, inside the
Timespan, cut by the final `| take N`, and evaluates nothing else.

Two comments in a query make it fail as Graph does: `// fake: throttle` (HTTP 429) and `// fake: refuse` (HTTP 400).
Not part of the application or its image.
"""

import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta
from typing import Annotated, Any
from urllib.parse import parse_qs

import httpx
from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

from stand_ins import defender_data
from stand_ins.kusto import DATABASE, Kusto, KustoError

CLIENT_ID = os.environ.get("FAKE_SECURITY_CLIENT_ID", "local-hunting-client")
CLIENT_SECRET = os.environ.get("FAKE_SECURITY_CLIENT_SECRET", "local-hunting-secret")
KUSTO_URL = os.environ.get("FAKE_SECURITY_KUSTO_URL", "")
TOKEN_SECONDS = 3600
GRAPH_TYPES = {"datetime": "DateTime", "string": "String", "long": "Int64", "int": "Int32", "bool": "Boolean",
               "boolean": "Boolean", "dynamic": "Object", "real": "Double", "double": "Double", "timespan": "TimeSpan",
               "guid": "Guid"}

app = FastAPI(title="Fake security platform API", docs_url=None, redoc_url=None)
_tokens: dict[str, float] = {}  # access token -> monotonic expiry
_loaded: set[str] = set()  # emulator URLs the synthetic tables were loaded into
_load_lock = threading.Lock()
_emulators: dict[str, Kusto] = {}  # one client per emulator URL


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
    bearer = (authorization or "").removeprefix("Bearer ")
    if _tokens.get(bearer, 0) < time.monotonic():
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
