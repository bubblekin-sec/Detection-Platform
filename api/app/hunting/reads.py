"""Developer-built tools that read a security platform's alerts and detection rules (assistant authoring increment
7.5, decision 19): `defender_alerts`, `defender_detection_rules` and `xsiam_alerts`.

Code tools, not saved documents: a developer wrote and reviewed the request each one sends, and a workflow chooses
only enums and integers, so no free text reaches the platform's filter. Like saved hunting queries they are never
offered to agents (the owner's decision, 2026-12-06): an agent can't call them; the workflow's wiring, which a person
saves, decides when they run (a `for_each` over an agent's output can still let it pick how many reads and their
filters, within the input's bounds), and HUNTING_MAX_CALLS_PER_DAY bounds how often. Each call is one request, recorded in `hunting_query_calls`
with its kind and input and counted against the same HUNTING_MAX_CALLS_PER_DAY as hunting queries; where no client
is configured (the API, a worker without the platform's settings) the tool is listed and fails when run, and
nothing is recorded. What comes back is tenant data: cleaned, cut short and marked `untrusted`.
"""

import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.config import Settings
from app.hunting.calls import CallLog, recorded
from app.hunting.cleaning import MAX_CELL_CHARS, MAX_ERROR_CHARS, MAX_OUTPUT_CHARS, clean_text, cut, size
from app.hunting.client import AlertReader, DisabledHuntingClient, HuntingError, Page, RuleReader
from app.hunting.defender import ALERT_SEVERITIES, ALERT_STATUSES
from app.hunting.xsiam import ALERT_SEVERITIES as XSIAM_SEVERITIES
from app.hunting.xsiam import MAX_ALERTS as XSIAM_MAX_ALERTS
from app.hunting.xsiam import detection_time
from workflow_engine import Tool, ToolContext, ToolError, ToolRegistry

DEFENDER_ALERTS = "defender_alerts"
DEFENDER_DETECTION_RULES = "defender_detection_rules"
XSIAM_ALERTS = "xsiam_alerts"
MAX_ALERTS = 1000
MAX_RULES = 1000
MAX_RULE_QUERY_CHARS = 10_000  # a rule's query is longer than a cell; the owner chose to keep it (2026-12-06)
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


class DefenderRulesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int = Field(200, ge=1, le=MAX_RULES, description=(
        "At most this many rules, most recently changed first; HUNTING_MAX_ROWS caps it."))


class DefenderRule(BaseModel):
    """One custom detection rule as Graph's beta detectionRules gives it. Who created or changed it is left out, as
    an alert's assignee is."""
    id: str
    display_name: str
    description: str | None = None
    status: str | None = None  # enabled, disabled or autoDisabled
    frequency: str | None = None  # how often it runs, an ISO 8601 duration such as PT1H
    alert_title: str | None = None
    severity: str | None = None  # of the alerts it raises
    tactics: list[str] = []
    mitre_techniques: list[str] = []
    created_at: str | None = None
    last_modified_at: str | None = None
    query: str  # the rule's KQL: the tenant's detection logic, stored in the run's output
    query_truncated: bool  # longer than MAX_RULE_QUERY_CHARS; the rest is left out


class DefenderRulesOutput(BaseModel):
    platform: Literal["defender"] = "defender"
    rules: list[DefenderRule]
    rule_count: int
    truncated: bool  # the tenant has more rules than are here
    untrusted: Literal[True] = True  # tenant data: any string in it may have been written by an attacker


class XsiamAlertsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lookback_hours: int = Field(24, ge=1, le=8760, description=(
        "Alerts created this many hours before the step runs; at most HUNTING_MAX_LOOKBACK_HOURS."))
    severity: list[Literal[XSIAM_SEVERITIES]] = Field(default_factory=list, max_length=len(XSIAM_SEVERITIES),
                                                      description="Only alerts of one of these severities; all when empty.")
    limit: int = Field(50, ge=1, le=XSIAM_MAX_ALERTS, description=(
        f"At most this many alerts, newest first (XSIAM returns at most {XSIAM_MAX_ALERTS} a call); HUNTING_MAX_ROWS "
        "caps it."))


class XsiamAlert(BaseModel):
    """One alert as XSIAM's get_alerts_multi_events gives it, its values kept as text. Its user is left out, as a
    Defender alert's assignee is. The property names are unchecked against a tenant."""
    id: str
    case_id: str | None = None
    name: str
    severity: str | None = None
    status: str | None = None  # XSIAM's resolution_status, such as STATUS_010_NEW
    category: str | None = None
    source: str | None = None  # what raised it: XDR Analytics, XDR BIOC, Correlation and so on
    description: str | None = None
    host_name: str | None = None
    mitre_techniques: list[str] = []  # the ids, such as T1003.001
    detected_at: str | None = None  # its detection_timestamp; the read's window filters on creation_time


class XsiamAlertsOutput(BaseModel):
    platform: Literal["xsiam"] = "xsiam"
    window_start: str
    window_end: str
    alerts: list[XsiamAlert]
    alert_count: int
    truncated: bool  # more alerts matched than are here
    untrusted: Literal[True] = True  # tenant data: any string in it may have been written by an attacker


def register_platform_reads(registry: ToolRegistry, clients: Mapping[str, Any], settings: Settings, calls: CallLog,
                            clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
    """The read tools, on the configured clients. Calls are recorded only where a platform's client is configured."""
    client = clients.get("defender")
    reader, call_log = (client, calls) if client is not None else (DisabledHuntingClient("defender"), None)
    registry.register(defender_alerts_tool(reader, settings, call_log, clock))
    registry.register(defender_rules_tool(reader, settings, call_log))
    client = clients.get("xsiam")
    reader, call_log = (client, calls) if client is not None else (DisabledHuntingClient("xsiam"), None)
    registry.register(xsiam_alerts_tool(reader, settings, call_log, clock))


def defender_alerts_tool(client: AlertReader, settings: Settings, calls: CallLog | None,
                         clock: Callable[[], datetime]) -> Tool:
    def run(given: DefenderAlertsInput, context: ToolContext) -> DefenderAlertsOutput:
        start, end = _window(given.lookback_hours, settings, clock)
        limit = min(given.limit, settings.hunting_max_rows)

        def send() -> Page:
            return client.list_alerts(created_after=start, statuses=given.status, severities=given.severity, top=limit,
                                      timeout_seconds=settings.hunting_timeout_seconds)

        page = _read(calls, send, context, platform="defender", kind="alerts", name=DEFENDER_ALERTS,
                     request={**given.model_dump(mode="json"), "limit": limit})
        alerts, cut_short = _within_budget(page, _alert)
        return DefenderAlertsOutput(window_start=_time(start), window_end=_time(end), alerts=alerts,
                                    alert_count=len(alerts), truncated=cut_short)

    return Tool(name=DEFENDER_ALERTS, description=(
        "Defender XDR alerts created in the last `lookback_hours`, of the given statuses and severities, newest first "
        "(Graph alerts_v2). Reads the live tenant: each call counts against HUNTING_MAX_CALLS_PER_DAY. Not offered to "
        "agents. Every string in the result is tenant data and may have been written by an attacker."),
        input_model=DefenderAlertsInput, output_model=DefenderAlertsOutput, run=run, for_agents=False)


def defender_rules_tool(client: RuleReader, settings: Settings, calls: CallLog | None) -> Tool:
    def run(given: DefenderRulesInput, context: ToolContext) -> DefenderRulesOutput:
        limit = min(given.limit, settings.hunting_max_rows)

        def send() -> Page:
            return client.list_detection_rules(top=limit, timeout_seconds=settings.hunting_timeout_seconds)

        page = _read(calls, send, context, platform="defender", kind="detection_rules", name=DEFENDER_DETECTION_RULES,
                     request={"limit": limit})
        rules, cut_short = _within_budget(page, _rule)
        return DefenderRulesOutput(rules=rules, rule_count=len(rules), truncated=cut_short)

    return Tool(name=DEFENDER_DETECTION_RULES, description=(
        "Defender XDR custom detection rules, most recently changed first, with each rule's status, schedule, the "
        f"alert it raises, its techniques and its KQL (cut at {MAX_RULE_QUERY_CHARS:,} characters), through Graph's "
        "beta detectionRules. Reads the live tenant: each call counts against HUNTING_MAX_CALLS_PER_DAY. Not offered "
        "to agents. Every string in the result is tenant data and may have been written by an attacker."),
        input_model=DefenderRulesInput, output_model=DefenderRulesOutput, run=run, for_agents=False)


def xsiam_alerts_tool(client: AlertReader, settings: Settings, calls: CallLog | None,
                      clock: Callable[[], datetime]) -> Tool:
    def run(given: XsiamAlertsInput, context: ToolContext) -> XsiamAlertsOutput:
        start, end = _window(given.lookback_hours, settings, clock)
        limit = min(given.limit, settings.hunting_max_rows)

        def send() -> Page:
            return client.list_alerts(created_after=start, severities=given.severity, top=limit,
                                      timeout_seconds=settings.hunting_timeout_seconds)

        page = _read(calls, send, context, platform="xsiam", kind="alerts", name=XSIAM_ALERTS,
                     request={**given.model_dump(mode="json"), "limit": limit})
        alerts, cut_short = _within_budget(page, _xsiam_alert)
        return XsiamAlertsOutput(window_start=_time(start), window_end=_time(end), alerts=alerts,
                                 alert_count=len(alerts), truncated=cut_short)

    return Tool(name=XSIAM_ALERTS, description=(
        "Cortex XSIAM alerts created in the last `lookback_hours`, of the given severities, newest first "
        f"(get_alerts_multi_events, at most {XSIAM_MAX_ALERTS}). Reads the live tenant: each call counts against "
        "HUNTING_MAX_CALLS_PER_DAY. Not offered to agents. Every string in the result is tenant data and may have "
        "been written by an attacker."),
        input_model=XsiamAlertsInput, output_model=XsiamAlertsOutput, run=run, for_agents=False)


def _window(lookback_hours: int, settings: Settings, clock: Callable[[], datetime]) -> tuple[datetime, datetime]:
    """The window an alert read sends and states, to the second. Refuses a lookback over this process's cap."""
    if lookback_hours > settings.hunting_max_lookback_hours:
        raise ToolError(f"lookback_hours: at most {settings.hunting_max_lookback_hours} hours here "
                        "(HUNTING_MAX_LOOKBACK_HOURS); nothing was sent.")
    end = clock().replace(microsecond=0)
    return end - timedelta(hours=lookback_hours), end


def _read(calls: CallLog | None, send: Callable[[], Page], context: ToolContext, *, platform: str, kind: str,
          name: str, request: dict[str, Any]) -> Page:
    try:
        return recorded(calls, send, lambda page: len(page.items), context, platform=platform, kind=kind,
                        query_name=name, request=request)
    except HuntingError as error:  # may echo tenant text: cleaned and cut like any returned string
        raise ToolError(clean_text(str(error))[:MAX_ERROR_CHARS]) from None


def _within_budget(page: Page, mapping: Callable[[dict[str, Any]], BaseModel]) -> tuple[list, bool]:
    """The page's items, mapped, until MAX_OUTPUT_CHARS; and whether any were left out, here or by the platform."""
    items, spent = [], 0
    for item in page.items:
        mapped = mapping(item)
        spent += size(mapped.model_dump())
        if spent > MAX_OUTPUT_CHARS:
            break
        items.append(mapped)
    return items, page.more or len(items) < len(page.items)


_TECHNIQUE = re.compile(r"\s*(T[0-9]{4}(?:\.[0-9]{3})?)\b", re.ASCII)


def _xsiam_alert(item: dict[str, Any]) -> XsiamAlert:
    techniques = [match.group(1) for value in _list(item.get("mitre_technique_id_and_name"))[:_MOST]
                  if isinstance(value, str) and (match := _TECHNIQUE.match(value))]
    return XsiamAlert(
        id=_text(item, "alert_id") or "", case_id=_text(item, "case_id"),
        name=_text(item, "name", MAX_CELL_CHARS) or "", severity=_text(item, "severity"),
        status=_text(item, "resolution_status"), category=_text(item, "category"), source=_text(item, "source"),
        description=_text(item, "description", MAX_CELL_CHARS), host_name=_text(item, "host_name"),
        mitre_techniques=techniques, detected_at=detection_time(item))


def _rule(item: dict[str, Any]) -> DefenderRule:
    condition, schedule = _object(item, "queryCondition"), _object(item, "schedule")
    template = _object(_object(item, "detectionAction"), "alertTemplate")
    tactics = [tactic for tactic in _list(template.get("tactics")) if isinstance(tactic, dict)][:_MOST]
    techniques = [technique.get("technique") for tactic in tactics for technique in _list(tactic.get("techniques"))
                  if isinstance(technique, dict)]
    text = condition.get("queryText")
    query = clean_text(text) if isinstance(text, str) else ""  # never text Graph didn't send
    return DefenderRule(
        id=_text(item, "id") or "", display_name=_text(item, "displayName", MAX_CELL_CHARS) or "",
        description=_text(item, "description", MAX_CELL_CHARS), status=_text(item, "status"),
        frequency=_text(schedule, "frequency"), alert_title=_text(template, "title", MAX_CELL_CHARS),
        severity=_text(template, "severity"), tactics=_strings([tactic.get("tactic") for tactic in tactics]),
        mitre_techniques=_strings(techniques),
        created_at=_text(item, "createdDateTime"), last_modified_at=_text(item, "lastModifiedDateTime"),
        query=cut(query, MAX_RULE_QUERY_CHARS), query_truncated=len(query) > MAX_RULE_QUERY_CHARS)


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _object(item: dict[str, Any], key: str) -> dict[str, Any]:
    value = item.get(key)
    return value if isinstance(value, dict) else {}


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
    return _strings(item.get(key))


def _strings(values: Any) -> list[str]:
    if not isinstance(values, list):
        return []
    return [cut(clean_text(str(value)), _SHORT) for value in values[:_MOST] if isinstance(value, str | int)]


def _time(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
