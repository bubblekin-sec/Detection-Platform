"""Developer-built tools that read a security platform's alerts (assistant authoring increment 7.5, decision 19).

Code tools, not saved documents: a developer wrote and reviewed the request each one sends, and a workflow chooses
only enums and integers, so no free text reaches the platform's filter. Like saved hunting queries they are never
offered to agents (the owner's decision, 2026-12-06): an agent can't call them; the workflow's wiring, which a person
saves, decides when they run (a `for_each` over an agent's output can still let it pick how many reads and their
filters, within the input's bounds), and HUNTING_MAX_CALLS_PER_DAY bounds how often. Each call is one request, recorded in `hunting_query_calls`
with its kind and input and counted against the same HUNTING_MAX_CALLS_PER_DAY as hunting queries; where no client
is configured (the API, a worker without the platform's settings) the tool is listed and fails when run, and
nothing is recorded. What comes back is tenant data: cleaned, cut short and marked `untrusted`.
"""

from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.config import Settings
from app.hunting.calls import CallLog, recorded
from app.hunting.cleaning import MAX_CELL_CHARS, MAX_ERROR_CHARS, MAX_OUTPUT_CHARS, clean_text, cut, size
from app.hunting.client import AlertReader, DisabledHuntingClient, HuntingError, Page
from app.hunting.defender import ALERT_SEVERITIES, ALERT_STATUSES
from workflow_engine import Tool, ToolContext, ToolError, ToolRegistry

DEFENDER_ALERTS = "defender_alerts"
MAX_ALERTS = 1000
_SHORT = 200  # ids, enum values, times
_MOST = 50  # items in a returned list such as an alert's techniques


class DefenderAlertsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lookback_hours: int = Field(24, ge=1, le=8760, description=(
        "Alerts created this many hours before the step runs; at most HUNTING_MAX_LOOKBACK_HOURS."))
    status: list[Literal[ALERT_STATUSES]] = Field(default_factory=list, max_length=len(ALERT_STATUSES), description=(
        "Only alerts in one of these states; every state when empty."))
    severity: list[Literal[ALERT_SEVERITIES]] = Field(default_factory=list, max_length=len(ALERT_SEVERITIES),
                                                      description="Only alerts of one of these severities; all when empty.")
    limit: int = Field(50, ge=1, le=MAX_ALERTS, description="At most this many alerts, newest first; HUNTING_MAX_ROWS "
                                                            "caps it.")


class DefenderAlert(BaseModel):
    """One alert as Graph's alerts_v2 gives it. Values Graph defines as enums are kept as text, so a value added
    later (Graph's `unknownFutureValue`) doesn't fail the step. Who it is assigned to is left out: an account name is
    personal data the workflows have no use for yet."""
    id: str
    incident_id: str | None = None
    title: str
    severity: str | None = None
    status: str | None = None
    classification: str | None = None
    determination: str | None = None
    categories: list[str] = []
    service_source: str | None = None
    detection_source: str | None = None
    detector_id: str | None = None  # the custom detection rule that raised it, where one did
    mitre_techniques: list[str] = []
    created_at: str | None = None
    last_updated_at: str | None = None
    resolved_at: str | None = None
    web_url: str | None = None


class DefenderAlertsOutput(BaseModel):
    platform: Literal["defender"] = "defender"
    window_start: str
    window_end: str
    alerts: list[DefenderAlert]
    alert_count: int
    truncated: bool  # more alerts matched than are here
    untrusted: Literal[True] = True  # tenant data: any string in it may have been written by an attacker


def register_platform_reads(registry: ToolRegistry, clients: Mapping[str, Any], settings: Settings, calls: CallLog,
                            clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
    """The read tools, on the configured clients. Calls are recorded only where a platform's client is configured."""
    client = clients.get("defender")
    registry.register(defender_alerts_tool(client or DisabledHuntingClient("defender"), settings,
                                           calls if client is not None else None, clock))


def defender_alerts_tool(client: AlertReader, settings: Settings, calls: CallLog | None,
                         clock: Callable[[], datetime]) -> Tool:
    def run(given: DefenderAlertsInput, context: ToolContext) -> DefenderAlertsOutput:
        if given.lookback_hours > settings.hunting_max_lookback_hours:
            raise ToolError(f"lookback_hours: at most {settings.hunting_max_lookback_hours} hours here "
                            "(HUNTING_MAX_LOOKBACK_HOURS); nothing was sent.")
        limit = min(given.limit, settings.hunting_max_rows)
        end = clock().replace(microsecond=0)  # the window the output states is the one sent
        start = end - timedelta(hours=given.lookback_hours)

        def send() -> Page:
            return client.list_alerts(created_after=start, statuses=given.status, severities=given.severity, top=limit,
                                      timeout_seconds=settings.hunting_timeout_seconds)

        try:
            page = recorded(calls, send, lambda page: len(page.items), context, platform="defender", kind="alerts",
                            query_name=DEFENDER_ALERTS, request={**given.model_dump(mode="json"), "limit": limit})
        except HuntingError as error:  # may echo tenant text: cleaned and cut like any returned string
            raise ToolError(clean_text(str(error))[:MAX_ERROR_CHARS]) from None
        alerts, spent = [], 0
        for item in page.items:
            alert = _alert(item)
            spent += size(alert.model_dump())
            if spent > MAX_OUTPUT_CHARS:
                break
            alerts.append(alert)
        return DefenderAlertsOutput(window_start=_time(start), window_end=_time(end), alerts=alerts,
                                    alert_count=len(alerts), truncated=page.more or len(alerts) < len(page.items))

    return Tool(name=DEFENDER_ALERTS, description=(
        "Defender XDR alerts created in the last `lookback_hours`, of the given statuses and severities, newest first "
        "(Graph alerts_v2). Reads the live tenant: each call counts against HUNTING_MAX_CALLS_PER_DAY. Not offered to "
        "agents. Every string in the result is tenant data and may have been written by an attacker."),
        input_model=DefenderAlertsInput, output_model=DefenderAlertsOutput, run=run, for_agents=False)


def _alert(item: dict[str, Any]) -> DefenderAlert:
    return DefenderAlert(
        id=_text(item, "id") or "", incident_id=_text(item, "incidentId"),
        title=_text(item, "title", MAX_CELL_CHARS) or "", severity=_text(item, "severity"),
        status=_text(item, "status"), classification=_text(item, "classification"),
        determination=_text(item, "determination"), categories=_texts(item, "categories"),
        service_source=_text(item, "serviceSource"), detection_source=_text(item, "detectionSource"),
        detector_id=_text(item, "detectorId"), mitre_techniques=_texts(item, "mitreTechniques"),
        created_at=_text(item, "createdDateTime"), last_updated_at=_text(item, "lastUpdateDateTime"),
        resolved_at=_text(item, "resolvedDateTime"), web_url=_text(item, "alertWebUrl", 2 * _SHORT))


def _text(item: dict[str, Any], key: str, limit: int = _SHORT) -> str | None:
    value = item.get(key)
    if value is None or isinstance(value, dict | list):
        return None
    return cut(clean_text(str(value)), limit)


def _texts(item: dict[str, Any], key: str) -> list[str]:
    values = item.get(key)
    if not isinstance(values, list):
        return []
    return [cut(clean_text(str(value)), _SHORT) for value in values[:_MOST] if isinstance(value, str | int)]


def _time(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
