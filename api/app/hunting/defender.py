"""Defender XDR through Microsoft Graph: advanced hunting (`POST /v1.0/security/runHuntingQuery`), alerts
(`GET /v1.0/security/alerts_v2`) and custom detection rules (`GET /beta/security/rules/detectionRules`, a beta API
the owner accepted on 2026-12-06: Microsoft may change it, and it is the only method here on beta).

Signs in with an app registration's client credentials (assistant authoring decision 24; managed identity is the
enterprise preference and would be a second way to get the token). One of the two exceptions to "all outbound HTTP
goes through app/sources/fetch.py" (decision 29): it sends requests with a token to the two origins in settings, never to a
URL from a document, and follows no redirect, so the token can't be sent anywhere else.

Built only by app/hunting/factory.py, for the worker. Its errors become a step's error: they name the status and
Graph's error code and message, never a credential or a response body.
"""

import json
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from app.hunting.client import HuntingError, HuntingResult, Page

MAX_RESPONSE_BYTES = 32 * 1024 * 1024
_TOKEN_MARGIN_SECONDS = 120  # get a new token this long before the old one expires
_NAME = "Defender XDR"
# The values the alert reads may filter on. Graph also has `unknown` and `unknownFutureValue`, which a filter has no
# use for. The $filter text is built only from these and a formatted time, so nothing needs escaping.
ALERT_STATUSES = ("new", "inProgress", "resolved")
ALERT_SEVERITIES = ("informational", "low", "medium", "high")


@dataclass(frozen=True)
class _Request:
    """What a failure message calls the request, and the application permission it needs."""
    what: str
    noun: str
    permission: str


_HUNTING = _Request("hunting queries", "the query", "ThreatHunting.Read.All")
_ALERTS = _Request("alert reads", "the alert read", "SecurityAlert.Read.All")
_RULES = _Request("detection rule reads", "the detection rule read", "CustomDetection.Read.All")


class DefenderClient:
    def __init__(self, *, tenant_id: str, client_id: str, client_secret: str, graph_url: str, login_url: str,
                 http_client: httpx.Client | None = None, clock: Callable[[], float] = time.monotonic):
        self._token_url = f"{login_url.rstrip('/')}/{tenant_id}/oauth2/v2.0/token"
        self._query_url = f"{graph_url.rstrip('/')}/v1.0/security/runHuntingQuery"
        self._alerts_url = f"{graph_url.rstrip('/')}/v1.0/security/alerts_v2"
        self._rules_url = f"{graph_url.rstrip('/')}/beta/security/rules/detectionRules"
        self._scope = f"{graph_url.rstrip('/')}/.default"
        self._client_id, self._client_secret = client_id, client_secret
        self._http = http_client or httpx.Client(follow_redirects=False)
        self._clock = clock
        self._lock = threading.Lock()
        self._token: tuple[str, float] | None = None  # (access token, monotonic time it stops being used)

    def run(self, query: str, *, lookback_hours: int, timeout_seconds: float) -> HuntingResult:
        answer = self._call(_HUNTING, "POST", self._query_url, timeout_seconds,
                            json={"Query": query, "Timespan": f"PT{lookback_hours}H"})
        return _result(answer.json())

    def list_alerts(self, *, created_after: datetime, statuses: Sequence[str] = (), severities: Sequence[str] = (),
                    top: int, timeout_seconds: float) -> Page:
        """Alerts created after `created_after`, of any of the statuses and severities (all when empty), newest
        first, at most `top`. One request: a next page is never fetched, so `more` says whether there was one."""
        statuses, severities = tuple(statuses), tuple(severities)
        if created_after.tzinfo is None or top < 1:
            raise ValueError("created_after must be aware and top at least 1")
        if not set(statuses) <= set(ALERT_STATUSES) or not set(severities) <= set(ALERT_SEVERITIES):
            raise ValueError("unknown alert status or severity")
        clauses = [f"createdDateTime ge {created_after.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}"]
        for field, chosen, known in (("status", statuses, ALERT_STATUSES), ("severity", severities, ALERT_SEVERITIES)):
            if chosen:  # the client's own strings, in its own order: nothing of the caller's is formatted into OData
                clauses.append("(" + " or ".join(f"{field} eq '{value}'" for value in known if value in chosen) + ")")
        answer = self._call(_ALERTS, "GET", self._alerts_url, timeout_seconds,
                            params={"$filter": " and ".join(clauses), "$top": str(top + 1)})
        return _page(answer.json(), top, newest=("createdDateTime",))

    def list_detection_rules(self, *, top: int, timeout_seconds: float) -> Page:
        """The tenant's custom detection rules, most recently changed first, at most `top`, in one request."""
        if top < 1:
            raise ValueError("top must be at least 1")
        # $orderby is documented for detectionRules (not for alerts_v2), so the top N are the newest N
        answer = self._call(_RULES, "GET", self._rules_url, timeout_seconds,
                            params={"$orderby": "lastModifiedDateTime desc", "$top": str(top + 1)})
        return _page(answer.json(), top, newest=("lastModifiedDateTime", "createdDateTime"))

    def _call(self, request: _Request, method: str, url: str, timeout_seconds: float, **kwargs: Any) -> "_Answer":
        """The successful answer to one request with the app's token. Raises HuntingError."""
        deadline = self._clock() + timeout_seconds
        token = self._access_token(deadline)
        answer = self._send(method, url, deadline, headers={"Authorization": f"Bearer {token}"}, **kwargs)
        if answer.status == 401:
            with self._lock:
                if self._token is not None and self._token[0] == token:
                    self._token = None  # revoked or expired early: the next call signs in again
        if answer.status != 200:
            raise HuntingError(_query_failure(answer, request))
        return answer

    def _access_token(self, deadline: float) -> str:
        """A cached token, or a new one. A failure here is `sent=False`: no query reached the platform."""
        with self._lock:
            if self._token is not None and self._clock() < self._token[1]:
                return self._token[0]
            try:
                answer = self._send("POST", self._token_url, deadline, data={
                    "grant_type": "client_credentials", "client_id": self._client_id,
                    "client_secret": self._client_secret, "scope": self._scope})
                if answer.status != 200:
                    raise HuntingError(_sign_in_failure(answer))
                body = answer.json()
            except HuntingError as error:
                raise HuntingError(str(error), sent=False) from None
            token, lifetime = body.get("access_token"), body.get("expires_in")
            if not isinstance(token, str) or not token or not isinstance(lifetime, int | float):
                raise HuntingError(f"Signing in to {_NAME} returned no usable token; nothing was sent.", sent=False)
            self._token = (token, self._clock() + max(float(lifetime) - _TOKEN_MARGIN_SECONDS, 0))
            return token

    def _send(self, method: str, url: str, deadline: float, **kwargs: Any) -> "_Answer":
        """The answer with its body read (and decoded once, by httpx), within MAX_RESPONSE_BYTES and the deadline.

        httpx bounds each wait (connecting, sending, each read) by what remains of the deadline, and the deadline is
        checked again after each chunk, so a slow body can take up to about twice the timeout in all."""
        remaining = deadline - self._clock()
        if remaining <= 0:
            raise HuntingError(f"{_NAME} did not answer in time.")
        try:
            with self._http.stream(method, url, timeout=httpx.Timeout(remaining), follow_redirects=False,
                                   **kwargs) as response:
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise HuntingError(f"{_NAME} answered with more than {MAX_RESPONSE_BYTES // 2**20} MB; "
                                           "ask for fewer rows or columns.")
                    if self._clock() > deadline:
                        raise HuntingError(f"{_NAME} did not answer in time.")
                return _Answer(response.status_code, response.headers.get("Retry-After", ""), bytes(body))
        except httpx.TimeoutException:
            raise HuntingError(f"{_NAME} did not answer in time.") from None
        except httpx.HTTPError as error:
            raise HuntingError(f"Could not reach {_NAME} ({type(error).__name__}).") from None


@dataclass(frozen=True)
class _Answer:
    status: int
    retry_after: str
    body: bytes

    def json(self, *, strict: bool = True) -> dict[str, Any]:
        """The body as a JSON object; with strict=False, an empty dict when it isn't one."""
        try:
            parsed = json.loads(self.body)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            return parsed
        if strict:
            raise HuntingError(f"{_NAME} answered with something other than a JSON object.")
        return {}


def _result(body: dict[str, Any]) -> HuntingResult:
    schema, results = body.get("schema"), body.get("results")
    if not isinstance(schema, list) or not isinstance(results, list):
        raise HuntingError(f"{_NAME} answered without a schema and results.")
    if not all(isinstance(column, dict) for column in schema) or not all(isinstance(row, dict) for row in results):
        raise HuntingError(f"{_NAME} answered with a column or row that is not an object.")
    columns = [{"name": str(column.get("name", "")), "type": str(column.get("type", ""))} for column in schema]
    return HuntingResult(columns=columns, rows=results)


def _page(body: dict[str, Any], top: int, *, newest: tuple[str, ...]) -> Page:
    """`newest` names the time to sort on, then those to fall back on where it is missing or unreadable."""
    items = body.get("value")
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise HuntingError(f"{_NAME} answered without a list of objects.")
    # Sorted here too: alerts_v2 documents no $orderby, so which alerts came back when there were more is Graph's choice
    items = sorted(items, key=lambda item: max(_when(item.get(name)) for name in newest), reverse=True)
    return Page(items=items[:top], more=len(items) > top or bool(body.get("@odata.nextLink")))


def _when(value: Any) -> datetime:
    """A Graph time (`Z`, up to seven fractional digits) as a datetime; the earliest time when it isn't one."""
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            parsed = None
        if parsed is not None:
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return datetime.min.replace(tzinfo=UTC)


def _graph_error(answer: _Answer) -> str:
    """Graph's `error.code: error.message`, cut short; empty when the body isn't Graph's error shape."""
    error = answer.json(strict=False).get("error")
    if not isinstance(error, dict):
        return ""
    parts = [str(error.get(key)) for key in ("code", "message") if error.get(key)]
    return ": ".join(parts)[:400]


def _query_failure(answer: _Answer, request: _Request) -> str:
    status, detail = answer.status, _graph_error(answer)
    if status == 429:
        wait = answer.retry_after
        after = f" in {wait} s" if wait.isdigit() else " later"
        return f"{_NAME} is throttling {request.what} (HTTP 429); try again{after}."
    if status == 400:
        return f"{_NAME} refused {request.noun} (HTTP 400){': ' + detail if detail else ''}."
    if status == 401:
        return f"{_NAME} refused the app's token (HTTP 401); the next call signs in again."
    if status == 403:
        return (f"{_NAME} refused the app's access (HTTP 403): the app registration needs the "
                f"{request.permission} application permission, with admin consent.")
    if 300 <= status < 400:
        return f"{_NAME} answered with a redirect (HTTP {status}), which is not followed."
    return f"{_NAME} answered HTTP {status}{': ' + detail if detail else ''}."


def _sign_in_failure(answer: _Answer) -> str:
    """The status and Entra's error and AADSTS codes; its description can quote the request, so it is left out."""
    body = answer.json(strict=False)
    error = body.get("error") if isinstance(body.get("error"), str) else None
    codes = body.get("error_codes") if isinstance(body.get("error_codes"), list) else []
    codes = [f"AADSTS{code}" for code in codes if isinstance(code, int)][:3]
    detail = ", ".join(([error[:60]] if error else []) + codes)
    return (f"Signing in to {_NAME} failed (HTTP {answer.status}{', ' + detail if detail else ''}); "
            "check HUNTING_DEFENDER_TENANT_ID, HUNTING_DEFENDER_CLIENT_ID and HUNTING_DEFENDER_CLIENT_SECRET. "
            "Nothing was sent.")
