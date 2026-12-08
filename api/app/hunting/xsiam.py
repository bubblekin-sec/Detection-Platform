"""Cortex XSIAM's public API: alerts (`POST /public_api/v2/alerts/get_alerts_multi_events`), correlation rules
(`POST /public_api/v1/correlations/get`) and XQL queries (`POST /public_api/v1/xql/start_xql_query`, then
`get_query_results` until the query has finished).

Signs each request with an advanced API key (Palo Alto's "make your first API call" page, read 2026-12-06): a
64-character random nonce and the time in milliseconds go in `x-xdr-nonce` and `x-xdr-timestamp`, the key's id in
`x-xdr-auth-id`, and `Authorization` carries the hex SHA-256 of key + nonce + timestamp, never the key itself. A
standard key (sent as is) would be a second way to build these headers. One of the exceptions to "all outbound HTTP
goes through app/sources/fetch.py" (decision 29): it POSTs only to the API origin in settings and follows no redirect.

Built only by app/hunting/factory.py, for the worker. Its errors name the status and XSIAM's error code and message,
never the key, its hash or a response body. The alert request body, the alert properties and the error shape follow
the legacy v1 reference and search results; the v2 reference page could not be read, so each is a tenant-only check.
The correlation rule request (`request_data` with `filters`, `search_from`, `search_to` and `extended_view`; the
rules in a top-level `objects`, as its tests mock the answer) and the rule properties follow Palo Alto's own XSOAR integration (demisto/content,
Packs/CortexXDR/Integrations/CortexXDRIR at commit 74d3abf, 2026-11-04: `get_correlation_rules` and the outputs of
`xdr-correlation-rule-list`); the reference page could not be read, so they too are tenant-only checks. So do the XQL
requests (Palo Alto's XSOAR module CoreXQLApiModule at commit 1dc52e5, 2026-08-27, and its tests): the start answers
`{"reply": "<query id>"}`; the results answer `{"reply": {"status": "PENDING"|"SUCCESS"|"FAIL", "number_of_results",
"results": {"data": [...]}}}`, or `results.stream_id` above 1,000 results, which is never read (saved.py asks for at
most 1,000); a failed query carries `error` (text or an object) or `error_message`. No cancel is known, so a query
still running at the deadline is left running.
"""

import hashlib
import math
import secrets
import string
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any, NamedTuple

import httpx

from app.hunting.client import HuntingError, HuntingResult, Page
from app.hunting.transport import Answer, send

_NAME = "XSIAM"
MAX_ALERTS = 100  # results one call may ask for (search_to - search_from)
MAX_RULES = 100  # the same for correlation rules: no larger page is documented
FIRST_POLL_SECONDS = 1.0  # the wait before the first poll of a running query; it doubles up to the next
MAX_POLL_SECONDS = 5.0
# The severities an alert read may filter on; XSIAM's own vocabulary, unchecked against a tenant
ALERT_SEVERITIES = ("informational", "low", "medium", "high", "critical")
_NONCE = string.ascii_letters + string.digits


class XsiamClient:
    def __init__(self, *, url: str, key_id: str, key: str, http_client: httpx.Client | None = None,
                 clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep):
        origin = url.rstrip("/")
        self._alerts_url = f"{origin}/public_api/v2/alerts/get_alerts_multi_events"
        self._rules_url = f"{origin}/public_api/v1/correlations/get"
        self._start_url = f"{origin}/public_api/v1/xql/start_xql_query"
        self._results_url = f"{origin}/public_api/v1/xql/get_query_results"
        self._key_id, self._key = key_id, key
        self._http = http_client or httpx.Client(follow_redirects=False)
        self._clock, self._wall, self._sleep = clock, wall, sleep

    def run(self, query: str, *, lookback_hours: int, timeout_seconds: float) -> HuntingResult:
        """Start the query text as given over the last `lookback_hours`, then poll its results until it has finished,
        all within `timeout_seconds`. Raises HuntingError; one that comes after the start leaves the query running."""
        deadline = self._clock() + timeout_seconds
        start = {"request_data": {"query": query, "timeframe": {"relativeTime": lookback_hours * 3_600_000}}}
        query_id = self._signed(self._start_url, start, _XQL, deadline).get("reply")
        if not isinstance(query_id, str | int) or isinstance(query_id, bool) or not str(query_id).strip():
            raise HuntingError(f"{_NAME} started the query without saying its id.")
        poll = {"request_data": {"query_id": str(query_id), "pending_flag": True, "format": "json"}}
        wait = FIRST_POLL_SECONDS
        while True:
            try:
                reply = self._signed(self._results_url, poll, _XQL, deadline).get("reply")
            except HuntingError as error:  # the query was started: say it may still be running
                if self._clock() >= deadline:
                    raise HuntingError(_still_running(timeout_seconds)) from None
                raise HuntingError(f"{error} The query was started and may still be running on the tenant.") from None
            status = reply.get("status") if isinstance(reply, dict) else None
            if status == "SUCCESS":
                return _xql_result(reply)
            if status == "FAIL":
                raise HuntingError(f"{_NAME} could not run the query: {_xql_error(reply)}")
            if status != "PENDING":
                raise HuntingError(f"{_NAME} answered without the query's status.")
            remaining = deadline - self._clock()
            if remaining > 0:
                self._sleep(min(wait, remaining))
            if self._clock() >= deadline:
                raise HuntingError(_still_running(timeout_seconds))
            wait = min(wait * 2, MAX_POLL_SECONDS)

    def list_alerts(self, *, created_after: datetime, statuses: Sequence[str] = (), severities: Sequence[str] = (),
                    top: int, timeout_seconds: float) -> Page:
        """Alerts created after `created_after`, of any of the severities (all when empty), newest first, at most
        `top` (up to MAX_ALERTS). One request; `more` when XSIAM counts more than came back. No status filter: XSIAM's
        alert status values are unchecked, so `statuses` must be empty."""
        statuses, severities = tuple(statuses), tuple(severities)
        if created_after.tzinfo is None or not 1 <= top <= MAX_ALERTS or statuses:
            raise ValueError("created_after must be aware, top 1 to 100, and no statuses")
        if not set(severities) <= set(ALERT_SEVERITIES):
            raise ValueError("unknown alert severity")
        filters: list[dict[str, Any]] = [
            {"field": "creation_time", "operator": "gte", "value": int(created_after.timestamp() * 1000)}]
        if severities:  # the client's own strings, in its own order
            filters.append({"field": "severity", "operator": "in",
                            "value": [value for value in ALERT_SEVERITIES if value in severities]})
        body = {"request_data": {"filters": filters, "search_from": 0, "search_to": top,
                                 "sort": {"field": "creation_time", "keyword": "desc"}}}
        reply, alerts = self._post(self._alerts_url, body, "alerts", timeout_seconds)
        total = reply.get("total_count")
        items = sorted(alerts, key=lambda alert: _number(alert.get("detection_timestamp")), reverse=True)[:top]
        return Page(items=items, more=len(alerts) > top or (isinstance(total, int) and total > len(items)))

    def list_detection_rules(self, *, top: int, timeout_seconds: float) -> Page:
        """At most `top` (up to MAX_RULES) correlation rules, in the order XSIAM sends them (no sort is documented,
        and no rule property says when it changed). One request for one more than `top` where the page allows it;
        `more` when more came back or XSIAM counts more than came back. The rules are read from the top-level
        `objects`, as the XSOAR integration reads them, or from under `reply`, as alerts come."""
        if not 1 <= top <= MAX_RULES:
            raise ValueError("top must be 1 to 100")
        body = {"request_data": {"filters": [], "search_from": 0, "search_to": min(top + 1, MAX_RULES),
                                 "extended_view": False}}
        reply, rules = self._post(self._rules_url, body, "objects", timeout_seconds)
        total = reply.get("objects_count")
        items = rules[:top]
        return Page(items=items, more=len(rules) > top or (isinstance(total, int) and not isinstance(total, bool)
                                                           and total > len(items)))

    def _post(self, url: str, body: dict[str, Any], key: str, timeout_seconds: float
              ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Send one signed request; the object holding the list under `key` (XSIAM's `reply`, or for rules the
        body itself when `reply` doesn't hold them) and that list."""
        what = _READS[key]
        whole = self._signed(url, body, what, self._clock() + timeout_seconds)
        reply = whole.get("reply")
        if key == "objects" and not (isinstance(reply, dict) and key in reply):
            reply = whole
        items = reply.get(key) if isinstance(reply, dict) else None
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise HuntingError(f"{_NAME} answered without a list of {what.plural}.")
        return reply, items

    def _signed(self, url: str, body: dict[str, Any], what: "_Read", deadline: float) -> dict[str, Any]:
        """Send one signed request within the deadline; the answer's JSON object, or a HuntingError saying what
        failed."""
        answer = send(self._http, self._clock, _NAME, "POST", url, deadline, json=body, headers=self._headers())
        if answer.status != 200:
            raise HuntingError(_failure(answer, what))
        return answer.json()

    def _headers(self) -> dict[str, str]:
        nonce = "".join(secrets.choice(_NONCE) for _ in range(64))
        timestamp = str(int(self._wall()) * 1000)
        digest = hashlib.sha256(f"{self._key}{nonce}{timestamp}".encode()).hexdigest()
        return {"x-xdr-auth-id": self._key_id, "x-xdr-nonce": nonce, "x-xdr-timestamp": timestamp,
                "Authorization": digest}


def _number(value: Any) -> float:
    """A time to sort on; anything that isn't a finite number sorts last."""
    if not isinstance(value, int | float) or isinstance(value, bool):
        return float("-inf")
    try:
        number = float(value)
    except OverflowError:
        return float("-inf")
    return number if math.isfinite(number) else float("-inf")


def _detail(answer: Answer) -> str:
    """XSIAM's `err_code: err_msg`, cut short; empty when the body isn't its error shape."""
    reply = answer.json(strict=False).get("reply")
    if not isinstance(reply, dict):
        return ""
    parts = [str(reply.get(key)) for key in ("err_code", "err_msg") if reply.get(key) not in (None, "")]
    return ": ".join(parts)[:400]


class _Read(NamedTuple):
    plural: str  # what came back: "alerts"
    read: str  # one request: "alert read"
    reads: str  # several: "alert reads"
    access: str  # what the key's role must allow: "read alerts"


_READS = {"alerts": _Read("alerts", "alert read", "alert reads", "read alerts"),
          "objects": _Read("correlation rules", "correlation rule read", "correlation rule reads",
                           "read correlation rules")}
_XQL = _Read("query results", "XQL query", "XQL queries", "run XQL queries")
_PARALLEL = "reached max allowed amount of parallel running queries"  # the XSOAR module's test for it


def _failure(answer: Answer, what: _Read) -> str:
    status, detail = answer.status, _detail(answer)
    suffix = f": {detail}" if detail else ""
    if _PARALLEL in detail.lower():
        return f"{_NAME} is already running as many queries as it allows (HTTP {status}); try again later."
    if status == 401:
        return (f"{_NAME} refused the API key (HTTP 401){suffix}; check HUNTING_XSIAM_API_KEY_ID and "
                "HUNTING_XSIAM_API_KEY (an advanced key), and that this machine's clock is right.")
    if status == 402:
        return f"{_NAME} refused the call: the tenant's licence doesn't cover it (HTTP 402){suffix}."
    if status == 403:
        return f"{_NAME} refused the API key's access (HTTP 403){suffix}: its role needs to {what.access}."
    if status == 429:
        wait = answer.retry_after
        return f"{_NAME} is throttling {what.reads} (HTTP 429); try again{f' in {wait} s' if wait.isdigit() else ' later'}."
    if status == 400 or status == 500:
        return f"{_NAME} refused the {what.read} (HTTP {status}){suffix}."
    if 300 <= status < 400:
        return f"{_NAME} answered with a redirect (HTTP {status}), which is not followed."
    return f"{_NAME} answered HTTP {status}{suffix}."


def _still_running(timeout_seconds: float) -> str:
    return (f"{_NAME} had not finished the query after {timeout_seconds:g} s (HUNTING_TIMEOUT_SECONDS). It may still "
            "be running on the tenant and using its quota; no cancel is sent.")


def _xql_result(reply: dict[str, Any]) -> HuntingResult:
    """A finished query's rows, with columns from their keys in the order first seen, each typed by the JSON type of
    its first value that isn't null (XSIAM's JSON answer carries no schema)."""
    results = reply.get("results")
    if isinstance(results, dict) and results.get("stream_id") is not None:
        raise HuntingError(f"{_NAME} answered with more than 1,000 results as a stream, which is not read; ask for "
                           "fewer rows.")
    rows = results.get("data") if isinstance(results, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise HuntingError(f"{_NAME} answered without the query's rows.")
    types: dict[str, str] = {}
    for row in rows:
        for name, value in row.items():
            if types.get(name, "null") == "null":
                types[name] = _json_type(value)
    count = reply.get("number_of_results")
    more = isinstance(count, int) and not isinstance(count, bool) and count > len(rows)
    return HuntingResult(columns=[{"name": str(name), "type": kind} for name, kind in types.items()], rows=rows,
                         more=more)


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    return "array" if isinstance(value, list) else "object"


def _xql_error(reply: dict[str, Any]) -> str:
    """A failed query's error, as XSIAM gives it: text, or an object read as `key: value` pairs."""
    error = reply.get("error") or reply.get("error_message") or "no reason given"
    if isinstance(error, dict):
        error = "; ".join(f"{key}: {value}" for key, value in error.items())
    return str(error)[:400]


def detection_time(alert: dict[str, Any]) -> str | None:
    """An alert's `detection_timestamp` (milliseconds) as ISO 8601 UTC, or None."""
    value = alert.get("detection_timestamp")
    if not isinstance(value, int | float) or isinstance(value, bool):
        return None
    try:
        return datetime.fromtimestamp(value / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return None
