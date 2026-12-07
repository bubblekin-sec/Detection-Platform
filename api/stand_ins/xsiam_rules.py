"""Synthetic Cortex XSIAM correlation rules in the shape of the public API's correlations/get, for the fake security
API (assistant authoring increment 7.5.5).

The property names are those Palo Alto's XSOAR integration lists for `xdr-correlation-rule-list` (demisto/content at
commit 74d3abf, 2026-11-04), as are the value forms: severities such as SEV_040_HIGH, `mitre_defs` as
{"TA0005 - Defense Evasion": ["T1014 - Rootkit"]}, `simple_schedule` such as "10 minutes". Unchecked against a
tenant. `xc3003` raises alert x1006 in xsiam_data.py (its `alert_name` is that alert's name). The XQL is plausible,
not run anywhere: nothing checks XQL yet (7.6).
"""

from typing import Any

# id, name, enabled, severity, mode, schedule, window, alert category, tactics and techniques, query
_RULES = [
    (3001, "Rare service installed on a server", True, "SEV_030_MEDIUM", "SCHEDULED", "1 hour", "1 hour",
     "PERSISTENCE", {"TA0003 - Persistence": ["T1543.003 - Create or Modify System Process: Windows Service"]},
     'dataset = xdr_data\n| filter event_type = ENUM.PROCESS and action_process_image_name = "sc.exe"\n'
     '| filter action_process_image_command_line contains "create"\n'
     "| fields agent_hostname, action_process_image_command_line"),
    (3002, "Archive staged before an upload", False, "SEV_020_LOW", "SCHEDULED", "1 day", "1 day", "EXFILTRATION",
     {"TA0009 - Collection": ["T1560.001 - Archive Collected Data: Archive via Utility"],
      "TA0010 - Exfiltration": ["T1048 - Exfiltration Over Alternative Protocol"]},
     'dataset = xdr_data\n| filter action_process_image_name in ("7z.exe", "rar.exe")\n'
     "| fields agent_hostname, action_process_image_command_line"),
    (3003, "Many failed logons, then a success", True, "SEV_040_HIGH", "SCHEDULED", "10 minutes", "30 minutes",
     "CREDENTIAL_ACCESS", {"TA0006 - Credential Access": ["T1110 - Brute Force"]},
     "dataset = xdr_data\n| filter event_type = ENUM.EVENT_LOG and action_evtlog_event_id in (4625, 4624)\n"
     "| comp count() as attempts by agent_hostname\n| filter attempts > 20"),
    (3004, "Cloud console sign-in from a new country", True, "SEV_050_CRITICAL", "REAL_TIME", None, None,
     "INITIAL_ACCESS", {"TA0001 - Initial Access": ["T1078.004 - Valid Accounts: Cloud Accounts"]},
     'dataset = cloud_audit_logs\n| filter operation_name = "ConsoleLogin"\n| fields caller_ip_geolocation'),
]


def rules() -> list[dict[str, Any]]:
    """Every synthetic rule as correlations/get returns it, in the order they were made."""
    return [{
        "rule_id": rule_id, "name": name, "description": f"{name} (synthetic).", "is_enabled": enabled,
        "severity": severity, "user_defined_severity": None, "execution_mode": mode, "simple_schedule": schedule,
        "crontab": None, "timezone": "UTC", "search_window": window, "dataset": "alerts", "xql_query": query,
        "action": "ALERTS", "alert_name": name, "alert_category": category, "user_defined_category": None,
        "alert_description": f"{name} (synthetic).", "alert_domain": "DOMAIN_SECURITY",
        "alert_fields": {"hostname": "agent_hostname"}, "alert_type": None, "mitre_defs": mitre,
        "suppression_enabled": False, "suppression_duration": None, "suppression_fields": [],
        "investigation_query_link": query, "drilldown_query_timeframe": "ALERT", "mapping_strategy": "CUSTOM",
        "lookup_mapping": []}
        for rule_id, name, enabled, severity, mode, schedule, window, category, mitre, query in _RULES]
