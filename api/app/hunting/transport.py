"""One request to a security platform or lookup service, read within a size cap and a deadline, for the platform
clients (defender.py, xsiam.py) and app/enrichment/virustotal.py. They send only to origins fixed in settings and
follow no redirect, so a credential can't be sent anywhere else (assistant authoring decisions 29 and 35)."""

import ipaddress
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.hunting.client import HuntingError

MAX_RESPONSE_BYTES = 32 * 1024 * 1024


@dataclass(frozen=True)
class Answer:
    name: str  # the platform, for messages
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
            raise HuntingError(f"{self.name} answered with something other than a JSON object.")
        return {}


def send(http: httpx.Client, clock: Callable[[], float], name: str, method: str, url: str, deadline: float,
         **kwargs: Any) -> Answer:
    """The answer with its body read (and decoded once, by httpx), within MAX_RESPONSE_BYTES and the deadline.

    httpx bounds each wait (connecting, sending, each read) by what remains of the deadline, and the deadline is
    checked again after each chunk, so a slow body can take up to about twice the timeout in all."""
    remaining = deadline - clock()
    if remaining <= 0:
        raise HuntingError(f"{name} did not answer in time.")
    try:
        with http.stream(method, url, timeout=httpx.Timeout(remaining), follow_redirects=False, **kwargs) as response:
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > MAX_RESPONSE_BYTES:
                    raise HuntingError(f"{name} answered with more than {MAX_RESPONSE_BYTES // 2**20} MB; "
                                       "ask for fewer rows or columns.")
                if clock() > deadline:
                    raise HuntingError(f"{name} did not answer in time.")
            return Answer(name, response.status_code, response.headers.get("Retry-After", ""), bytes(body))
    except httpx.TimeoutException:
        raise HuntingError(f"{name} did not answer in time.") from None
    except httpx.HTTPError as error:
        raise HuntingError(f"Could not reach {name} ({type(error).__name__}).") from None


def fixed_origin(url: str, setting: str) -> str:
    """The origin a client sends to with a credential: https, or http to this machine or a single-label name (a
    compose service or a container app in the same environment). Raises ValueError naming `setting` otherwise."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (parts.scheme not in ("https", "http") or not host or parts.path.strip("/") or parts.query or parts.fragment
            or parts.username or parts.password):
        raise ValueError(f"{setting} must be an origin such as https://example.com, with no path.")
    if parts.scheme == "http" and not (host == "localhost" or "." not in host or _loopback(host)):
        raise ValueError(f"{setting} must use https unless it names this machine or a local service.")
    return f"{parts.scheme}://{parts.netloc}"


def _loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
