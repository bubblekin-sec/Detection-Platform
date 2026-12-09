"""VirusTotal's API v3: one lookup of a file hash, domain, IP address or URL (`GET /api/v3/files/{hash}`,
`/domains/{domain}`, `/ip_addresses/{ip}`, `/urls/{id}`, the URL's id being its unpadded base64url form), with the key
in the `x-apikey` header.

Only GETs: VirusTotal's POST endpoints submit files and URLs for scanning, and a lookup never does. An exception to
"all outbound HTTP goes through app/sources/fetch.py", as the security platform clients are (assistant authoring
decisions 29 and 35): it sends only to the origin in VIRUSTOTAL_URL and follows no redirect, so the key can't travel
anywhere else. Built only by app/enrichment/factory.py, for the worker. Its errors name the status and VirusTotal's
error code, never the key or a response body. What it reads from an answer (`data.attributes`: `last_analysis_stats`,
`reputation`, `tags`, `popular_threat_classification`, `registrar`, `creation_date`, `categories`, `asn`, `as_owner`,
`country`, ...) and the error shape (`{"error": {"code", "message"}}`) follow VirusTotal's API v3 reference as
remembered, not read against the service: a first real call is the check.
"""

import base64
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

import httpx

from app.enrichment.indicators import Indicator
from app.hunting.client import HuntingError
from app.hunting.transport import send

NAME = "VirusTotal"
PATHS = {"hash": "files", "domain": "domains", "ip": "ip_addresses", "url": "urls"}
GUI = {"hash": "file", "domain": "domain", "ip": "ip-address", "url": "url"}

# VirusTotal's error codes, in words a person running the workflow can act on.
ERRORS = {
    "QuotaExceededError": "VirusTotal's quota for this key is used up; try again later",
    "TooManyRequestsError": "VirusTotal's quota for this key is used up; try again later",
    "WrongCredentialsError": "VirusTotal refused the API key; check VIRUSTOTAL_API_KEY",
    "AuthenticationRequiredError": "VirusTotal refused the API key; check VIRUSTOTAL_API_KEY",
    "UserNotActiveError": "VirusTotal says this key's account isn't active",
    "ForbiddenError": "VirusTotal refused the lookup for this key",
    "InvalidArgumentError": "VirusTotal refused the indicator as invalid",
}


class LookupFailed(Exception):
    """A failure the person running the workflow should read. Never holds the key or a response body. `sent=False`
    when nothing reached the service (not configured): recorded `not_sent`, not counted against the day's cap."""

    def __init__(self, message: str, *, sent: bool = True):
        super().__init__(message)
        self.sent = sent


def url_id(url: str) -> str:
    return base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")


class VirusTotalClient:
    def __init__(self, *, url: str, api_key: str, http_client: httpx.Client | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self._origin = url.rstrip("/")
        self._key = api_key
        self._http = http_client or httpx.Client(follow_redirects=False)
        self._clock = clock

    def link(self, indicator: Indicator) -> str:
        """The indicator's page on VirusTotal's site, for a person to open."""
        key = url_id(indicator.value) if indicator.type == "url" else quote(indicator.value, safe="")
        return f"{self._origin}/gui/{GUI[indicator.type]}/{key}"

    def lookup(self, indicator: Indicator, *, timeout_seconds: float) -> dict[str, Any] | None:
        """The object's `attributes`, or None when VirusTotal has no record of it. Raises LookupFailed."""
        key = url_id(indicator.value) if indicator.type == "url" else quote(indicator.value, safe="")
        target = f"{self._origin}/api/v3/{PATHS[indicator.type]}/{key}"
        try:
            answer = send(self._http, self._clock, NAME, "GET", target, self._clock() + timeout_seconds,
                          headers={"x-apikey": self._key, "Accept": "application/json"})
        except HuntingError as error:
            raise LookupFailed(str(error)) from None
        body = answer.json(strict=False)
        error = body.get("error") if isinstance(body.get("error"), dict) else {}
        code = error.get("code") if isinstance(error.get("code"), str) else ""
        if answer.status == 404 and code == "NotFoundError":
            return None  # only VirusTotal's own answer: a proxy's or a wrong origin's 404 is a failure, not "unknown"
        if answer.status != 200:
            words = ERRORS.get(code) or (
                "VirusTotal's quota for this key is used up; try again later" if answer.status == 429
                else f"VirusTotal answered HTTP {answer.status}")
            raise LookupFailed(f"{words} (HTTP {answer.status}{f', {code[:60]}' if code else ''}).")
        data = body.get("data")
        attributes = data.get("attributes") if isinstance(data, dict) else None
        if not isinstance(attributes, dict):
            raise LookupFailed("VirusTotal answered without the object's attributes.")
        return attributes


class DisabledLookupClient:
    """The client of a process that may not send lookups: the API's, and a worker without VIRUSTOTAL_API_KEY."""

    def link(self, indicator: Indicator) -> str:
        return ""

    def lookup(self, indicator: Indicator, *, timeout_seconds: float) -> dict[str, Any] | None:
        raise LookupFailed("VirusTotal is not configured here; nothing was sent. A worker with VIRUSTOTAL_API_KEY "
                           "set looks indicators up.", sent=False)
