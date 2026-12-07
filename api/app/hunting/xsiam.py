"""Cortex XSIAM's public API: alerts (`POST /public_api/v2/alerts/get_alerts_multi_events`); XQL comes in 7.6.

Signs each request with an advanced API key (Palo Alto's "make your first API call" page, read 2026-12-06): a
64-character random nonce and the time in milliseconds go in `x-xdr-nonce` and `x-xdr-timestamp`, the key's id in
`x-xdr-auth-id`, and `Authorization` carries the hex SHA-256 of key + nonce + timestamp, never the key itself. A
standard key (sent as is) would be a second way to build these headers. One of the exceptions to "all outbound HTTP
goes through app/sources/fetch.py" (decision 29): it POSTs only to the API origin in settings and follows no redirect.

Built only by app/hunting/factory.py, for the worker. Its errors name the status and XSIAM's error code and message,
never the key, its hash or a response body. The request body, the alert properties and the error shape follow the
legacy v1 reference and search results; the v2 reference page could not be read, so each is a tenant-only check.
"""

import hashlib
import math
import secrets
import string
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

import httpx

from app.hunting.client import HuntingError, HuntingResult, Page
from app.hunting.transport import Answer, send

_NAME = "XSIAM"
MAX_ALERTS = 100  # results one call may ask for (search_to - search_from)
# The severities an alert read may filter on; XSIAM's own vocabulary, unchecked against a tenant
ALERT_SEVERITIES = ("informational", "low", "medium", "high", "critical")
_NONCE = string.ascii_letters + string.digits


class XsiamClient:
    def __init__(self, *, url: str, key_id: str, key: str, http_client: httpx.Client | None = None,
                 clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time):
        self._alerts_url = f"{url.rstrip('/')}/public_api/v2/alerts/get_alerts_multi_events"
        self._key_id, self._key = key_id, key
        self._http = http_client or httpx.Client(follow_redirects=False)
        self._clock, self._wall = clock, wall

    def run(self, query: str, *, lookback_hours: int, timeout_seconds: float) -> HuntingResult:
        raise HuntingError("XQL hunting queries are not built yet; nothing was sent.", sent=False)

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
        deadline = self._clock() + timeout_seconds
        answer = send(self._http, self._clock, _NAME, "POST", self._alerts_url, deadline, json=body,
                      headers=self._headers())
        if answer.status != 200:
            raise HuntingError(_failure(answer))
        reply = answer.json().get("reply")
        alerts = reply.get("alerts") if isinstance(reply, dict) else None
        if not isinstance(alerts, list) or not all(isinstance(alert, dict) for alert in alerts):
            raise HuntingError(f"{_NAME} answered without a list of alerts.")
        total = reply.get("total_count")
        items = sorted(alerts, key=lambda alert: _number(alert.get("detection_timestamp")), reverse=True)[:top]
        return Page(items=items, more=len(alerts) > top or (isinstance(total, int) and total > len(items)))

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


def _failure(answer: Answer) -> str:
    status, detail = answer.status, _detail(answer)
    suffix = f": {detail}" if detail else ""
    if status == 401:
        return (f"{_NAME} refused the API key (HTTP 401){suffix}; check HUNTING_XSIAM_API_KEY_ID and "
                "HUNTING_XSIAM_API_KEY (an advanced key), and that this machine's clock is right.")
    if status == 402:
        return f"{_NAME} refused the call: the tenant's licence doesn't cover it (HTTP 402){suffix}."
    if status == 403:
        return f"{_NAME} refused the API key's access (HTTP 403){suffix}: its role needs to read alerts."
    if status == 429:
        wait = answer.retry_after
        return f"{_NAME} is throttling alert reads (HTTP 429); try again{f' in {wait} s' if wait.isdigit() else ' later'}."
    if status == 400 or status == 500:
        return f"{_NAME} refused the alert read (HTTP {status}){suffix}."
    if 300 <= status < 400:
        return f"{_NAME} answered with a redirect (HTTP {status}), which is not followed."
    return f"{_NAME} answered HTTP {status}{suffix}."


def detection_time(alert: dict[str, Any]) -> str | None:
    """An alert's `detection_timestamp` (milliseconds) as ISO 8601 UTC, or None."""
    value = alert.get("detection_timestamp")
    if not isinstance(value, int | float) or isinstance(value, bool):
        return None
    try:
        return datetime.fromtimestamp(value / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return None
