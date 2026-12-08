"""What running a hunting query and reading alerts need from a security platform, and the client used when none is
configured.

One client per platform, built only by app/hunting/factory.py and only for the worker. The API's registry holds
none, so no route can send a query.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

PLATFORM_NAMES = {"defender": "Microsoft Defender XDR", "xsiam": "Cortex XSIAM"}
_SHORT_NAMES = {"defender": "Defender XDR", "xsiam": "XSIAM"}


class HuntingError(Exception):
    """A failure the person running the workflow should read (throttled, refused, timed out). Its message becomes
    the step's error, so it never holds a credential or a response body. `sent=False` when the query never reached
    the platform (signing in failed): such a call is recorded `not_sent` and doesn't count against the day's cap."""

    def __init__(self, message: str, *, sent: bool = True):
        super().__init__(message)
        self.sent = sent


@dataclass(frozen=True)
class HuntingResult:
    columns: list[dict[str, str]] = field(default_factory=list)  # {"name", "type"}, as the platform reports them
    rows: list[dict[str, Any]] = field(default_factory=list)
    more: bool = False  # the platform counted more results than it sent (XSIAM's number_of_results)


@dataclass(frozen=True)
class Page:
    """One request's items, as the platform sent them, and whether there were more than were asked for."""
    items: list[dict[str, Any]] = field(default_factory=list)
    more: bool = False


class HuntingClient(Protocol):
    def run(self, query: str, *, lookback_hours: int, timeout_seconds: float) -> HuntingResult:
        """Run the query text as given over the last `lookback_hours`. Raises HuntingError."""
        ...


class AlertReader(Protocol):
    def list_alerts(self, *, created_after: datetime, statuses: Sequence[str] = (), severities: Sequence[str] = (),
                    top: int, timeout_seconds: float) -> Page:
        """At most `top` alerts created after `created_after`, newest first, in one request. Raises HuntingError."""
        ...


class RuleReader(Protocol):
    def list_detection_rules(self, *, top: int, timeout_seconds: float) -> Page:
        """At most `top` of the platform's detection rules, in one request: Defender XDR's custom detection rules
        most recently changed first, XSIAM's correlation rules in the order it sends them. Raises HuntingError."""
        ...


class PlatformClient(HuntingClient, AlertReader, RuleReader, Protocol):
    """What app/hunting/factory.py builds for a platform."""


class DisabledHuntingClient:
    def __init__(self, platform: str):
        self._platform = _SHORT_NAMES.get(platform, platform)

    def run(self, query: str, *, lookback_hours: int, timeout_seconds: float) -> HuntingResult:
        raise HuntingError(f"Hunting is not configured for {self._platform} here; nothing was sent. "
                           "A worker with the platform's settings runs hunting queries.")

    def list_alerts(self, *, created_after: datetime, statuses: Sequence[str] = (), severities: Sequence[str] = (),
                    top: int, timeout_seconds: float) -> Page:
        raise HuntingError(f"Reading alerts is not configured for {self._platform} here; nothing was sent. "
                           "A worker with the platform's settings reads them.")

    def list_detection_rules(self, *, top: int, timeout_seconds: float) -> Page:
        raise HuntingError(f"Reading detection rules is not configured for {self._platform} here; nothing was sent. "
                           "A worker with the platform's settings reads them.")
