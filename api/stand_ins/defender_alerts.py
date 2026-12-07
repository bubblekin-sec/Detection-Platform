"""Synthetic Defender XDR alerts in the shape of Graph's alerts_v2, for the fake security API (assistant authoring
increment 7.5). The same six alerts as the AlertInfo table in defender_data.py (ids, titles, severities, ages,
techniques), with what only the alerts API has: status, classification, determination, incident and detector.

Unlike the hunting tables, these are dated from the `now` they are given, not from defender_data.NOW: an alert read
sends an absolute time (`createdDateTime ge ...`), worked out from the reader's own clock, so the fake dates its
alerts from its clock too (security_api.alerts_clock, the wall clock unless a test pins it).

Property names follow the alerts_v2 page on Microsoft Learn (read 2026-12-06); which of them a tenant fills in, and
the values of serviceSource and detectionSource, are unchecked against a tenant. Accounts and URLs are invented.
"""

from datetime import datetime, timedelta
from typing import Any

from stand_ins.defender_data import ALERTS

TENANT_ID = "00000000-0000-0000-0000-000000000001"

# id -> status, classification, determination, incident, detection source, detector, assigned to, hours to resolve
_STATE: dict[str, tuple[str, str | None, str | None, str, str, str, str | None, float | None]] = {
    "da0001": ("new", None, None, "101", "microsoftDefenderForEndpoint", "dd-ps-encoded", None, None),
    "da0002": ("inProgress", None, None, "101", "microsoftDefenderForEndpoint", "dd-lsass-dump",
               "analyst1@contoso.invalid", None),
    "da0003": ("new", None, None, "102", "microsoftDefenderForIdentity", "dd-new-country", None, None),
    "da0004": ("resolved", "truePositive", "malware", "103", "customDetection", "cd0001",
               "analyst2@contoso.invalid", 6),
    "da0005": ("resolved", "falsePositive", "notMalicious", "104", "antivirus", "dd-hacktool",
               "analyst1@contoso.invalid", 3),
    "da0006": ("inProgress", None, None, "105", "microsoftDefenderForOffice365", "dd-phish-delivered", None, None),
}
_SERVICE = {"microsoftDefenderForEndpoint": "microsoftDefenderForEndpoint", "antivirus": "microsoftDefenderForEndpoint",
            "customDetection": "microsoftDefenderForEndpoint", "microsoftDefenderForIdentity":
            "microsoftDefenderForIdentity", "microsoftDefenderForOffice365": "microsoftDefenderForOffice365"}


def _time(value: datetime | None) -> str | None:
    return None if value is None else value.strftime("%Y-%m-%dT%H:%M:%S.%f0Z")  # Graph's seven fractional digits


def alerts(now: datetime) -> list[dict[str, Any]]:
    """Every synthetic alert as alerts_v2 returns it, newest first, dated back from `now`."""
    out = []
    for alert_id, title, severity, category, hours, techniques in ALERTS:
        status, classification, determination, incident, source, detector, assigned, resolve = _STATE[alert_id]
        created = now - timedelta(hours=hours)
        resolved = created + timedelta(hours=resolve) if resolve is not None else None
        out.append({
            "id": alert_id, "providerAlertId": f"p-{alert_id}", "incidentId": incident, "status": status,
            "severity": severity.lower(), "classification": classification, "determination": determination,
            "serviceSource": _SERVICE[source], "detectionSource": source, "detectorId": detector,
            "tenantId": TENANT_ID, "title": title, "description": f"{title} (synthetic).", "recommendedActions": "",
            "category": category, "categories": [category], "assignedTo": assigned,
            "alertWebUrl": f"https://security.example.invalid/alerts/{alert_id}",
            "incidentWebUrl": f"https://security.example.invalid/incidents/{incident}",
            "actorDisplayName": None, "threatDisplayName": None, "threatFamilyName": None,
            "mitreTechniques": list(techniques), "createdDateTime": _time(created),
            "lastUpdateDateTime": _time(resolved or created + timedelta(minutes=10)),
            "resolvedDateTime": _time(resolved), "firstActivityDateTime": _time(created - timedelta(minutes=5)),
            "lastActivityDateTime": _time(created), "systemTags": [], "comments": [], "evidence": []})
    return out
