"""Synthetic Defender XDR custom detection rules in the shape of Graph's beta detectionRules, for the fake security
API (assistant authoring increment 7.5.3).

Each rule's query reads the synthetic tables in defender_data.py. `cd0001` is the rule behind alert da0004 in
defender_alerts.py (its `detectorId`), and its alert title is that alert's: whether a tenant's alerts name their
custom rule by the rule's `id` is unchecked. Property names follow the detectionRule pages on Microsoft Learn (read 2026-12-06), leaving out the ones
marked deprecated (`isEnabled`, `detectorId`, `lastRunDetails`, `schedule.period`); times are fixed, since nothing
filters rules by time. Accounts are invented.
"""

from typing import Any

_RULES = [
    ("cd0001", "Scheduled task created for persistence", "enabled", "medium", "Persistence", ["T1053.005"],
     "PT1H", "2026-10-02T08:00:00Z", "2026-11-20T09:30:00Z",
     'DeviceProcessEvents\n| where FileName =~ "schtasks.exe" and ProcessCommandLine has @"\\Users\\Public\\"\n'
     "| project Timestamp, DeviceId, DeviceName, ReportId, ProcessCommandLine"),
    ("cd0002", "LSASS memory dumped with comsvcs.dll", "enabled", "high", "CredentialAccess", ["T1003.001"],
     "PT1H", "2026-09-15T10:00:00Z", "2026-11-28T16:05:00Z",
     'DeviceProcessEvents\n| where FileName =~ "rundll32.exe" and ProcessCommandLine has_all ("comsvcs.dll", '
     '"MiniDump")\n| project Timestamp, DeviceId, DeviceName, ReportId, ProcessCommandLine'),
    ("cd0003", "certutil downloads a file", "disabled", "medium", "CommandAndControl", ["T1105"],
     "PT3H", "2026-08-01T12:00:00Z", "2026-08-01T12:00:00Z",
     'DeviceProcessEvents\n| where FileName =~ "certutil.exe" and ProcessCommandLine has "-urlcache"\n'
     "| project Timestamp, DeviceId, DeviceName, ReportId, ProcessCommandLine"),
    ("cd0004", "Encoded PowerShell started by an Office application", "autoDisabled", "low", "Execution",
     ["T1059.001"], "P1D", "2026-07-10T07:45:00Z", "2026-11-30T22:10:00Z",
     'DeviceProcessEvents\n| where InitiatingProcessFileName in~ ("winword.exe", "excel.exe")\n'
     '| where ProcessCommandLine has_any ("-enc", "-EncodedCommand")\n'
     "| project Timestamp, DeviceId, DeviceName, ReportId, ProcessCommandLine"),
]


def rules() -> list[dict[str, Any]]:
    """Every synthetic rule as detectionRules returns it, in the order they were made (the fake sorts them)."""
    out = [{
        "@odata.type": "#microsoft.graph.security.detectionRule", "id": rule_id, "displayName": name,
        "description": f"{name} (synthetic).", "status": status, "createdBy": "detections@contoso.invalid",
        "createdDateTime": created, "lastModifiedBy": "detections@contoso.invalid", "lastModifiedDateTime": modified,
        "queryCondition": {"queryText": query}, "schedule": {"frequency": frequency},
        "detectionAction": {
            "alertTemplate": {"title": name, "description": f"{name} (synthetic).", "severity": severity,
                              "recommendedActions": None, "entityMappings": [],
                              "tactics": [{"tactic": tactic, "techniques": [{"technique": technique}
                                                                           for technique in techniques]}]},
            "automatedActions": {"isolateDevices": [], "initiateInvestigations": []}}}
        for rule_id, name, status, severity, tactic, techniques, frequency, created, modified, query in _RULES]
    return sorted(out, key=lambda rule: rule["createdDateTime"])
