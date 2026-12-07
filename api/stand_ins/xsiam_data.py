"""Synthetic Cortex XSIAM alerts in the shape of the public API's get_alerts_multi_events, for the fake security API
(assistant authoring increment 7.5.4).

Dated from the `now` they are given (the fake's alerts_clock), as the Defender alerts are, since a read sends an
absolute time. The property names and values (`detection_timestamp` in milliseconds, `resolution_status` such as
STATUS_010_NEW, `case_id`, `mitre_technique_id_and_name`) are from memory of the legacy v1 reference and unchecked
against a tenant: the v2 reference could not be read. Hosts and users are invented.
"""

from datetime import datetime, timedelta
from typing import Any

# id, name, severity, category, source, hours before now, status, case, host, technique
_ALERTS = [
    ("x1001", "Credential dumping via comsvcs.dll", "high", "Credential Access", "XDR BIOC", 3, "STATUS_010_NEW",
     2001, "ws-fin-07", "T1003.001 - OS Credential Dumping: LSASS Memory"),
    ("x1002", "Suspicious PowerShell download cradle", "medium", "Execution", "XDR Analytics", 6,
     "STATUS_020_UNDER_INVESTIGATION", 2001, "ws-fin-07", "T1059.001 - Command and Scripting Interpreter: PowerShell"),
    ("x1003", "Port scan from an internal host", "low", "Discovery", "XDR Analytics", 15, "STATUS_040_RESOLVED", 2002,
     "srv-app-02", "T1046 - Network Service Discovery"),
    ("x1004", "Ransomware behaviour detected", "critical", "Impact", "XDR Agent", 22, "STATUS_010_NEW", 2003,
     "ws-hr-11", "T1486 - Data Encrypted for Impact"),
    ("x1005", "Unusual cloud API call", "informational", "Initial Access", "Correlation", 40, "STATUS_040_RESOLVED",
     2004, "cloud-shell", "T1078.004 - Valid Accounts: Cloud Accounts"),
    ("x1006", "Many failed logons, then a success", "high", "Credential Access", "Correlation", 100, "STATUS_010_NEW",
     2005, "srv-app-02", "T1110 - Brute Force"),
]


def alerts(now: datetime) -> list[dict[str, Any]]:
    """Every synthetic alert, newest first, dated back from `now`."""
    out = []
    for alert_id, name, severity, category, source, hours, status, case, host, technique in _ALERTS:
        detected = int((now - timedelta(hours=hours)).timestamp() * 1000)
        out.append({"alert_id": alert_id, "name": name, "description": f"{name} (synthetic).", "severity": severity,
                    "category": category, "source": source, "detection_timestamp": detected,
                    "local_insert_ts": detected + 60_000, "resolution_status": status, "case_id": case,
                    "host_name": host, "user_name": "corp\\user1", "action_pretty": "Detected",
                    "mitre_technique_id_and_name": [technique],
                    "mitre_tactic_id_and_name": [f"TA0000 - {category}"]})
    return out
