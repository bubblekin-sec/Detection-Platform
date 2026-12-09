"""Synthetic VirusTotal objects for the fake security API (security_api.py), in the shape of VirusTotal's API v3
(`{"data": {"id", "type", "attributes": {...}}}`), keyed the way the lookup client asks: a file by any of its hashes,
a domain, an IP address, a URL by its unpadded base64url id.

Nothing here describes a real threat. The files are hashes of made-up names; the domains are under example.net and
example.org, reserved for documentation (RFC 2606); the one IP is a public resolver, given a harmless record, since a
real address must never get a made-up malicious one (documentation addresses are refused before any lookup). Every
analysis is dated defender_data.NOW (2026-12-01 12:00 UTC).

Two domains behave otherwise: throttle.example.net answers 429 QuotaExceededError, broken.example.net 500.
"""

import base64
import hashlib
from typing import Any

from stand_ins.defender_data import NOW

ANALYSED = int(NOW.timestamp())
CREATED = ANALYSED - 9 * 86_400  # the domain was registered nine days before


def _stats(malicious: int, suspicious: int, harmless: int, undetected: int) -> dict[str, int]:
    return {"malicious": malicious, "suspicious": suspicious, "harmless": harmless, "undetected": undetected,
            "timeout": 0}


def _hashes(name: str) -> dict[str, str]:
    data = f"synthetic sample: {name}".encode()
    return {"sha256": hashlib.sha256(data).hexdigest(), "sha1": hashlib.sha1(data).hexdigest(),
            "md5": hashlib.md5(data).hexdigest()}


LOADER = _hashes("paper-lantern loader")
UPDATER = _hashes("signed updater")

_FILES = [
    ({**LOADER}, {
        "last_analysis_stats": _stats(41, 2, 0, 28), "last_analysis_date": ANALYSED, "reputation": -37,
        "tags": ["peexe", "signed", "spreader"], "type_description": "Win32 EXE", "size": 482_304,
        "meaningful_name": "update-check.exe",
        "popular_threat_classification": {"suggested_threat_label": "trojan.lantern/loader"}}),
    ({**UPDATER}, {
        "last_analysis_stats": _stats(0, 0, 0, 71), "last_analysis_date": ANALYSED, "reputation": 12,
        "tags": ["peexe", "signed"], "type_description": "Win32 EXE", "size": 1_204_224,
        "meaningful_name": "updater.exe"}),
]

DOMAINS: dict[str, dict[str, Any]] = {
    "update-check.example.net": {
        "last_analysis_stats": _stats(9, 3, 55, 23), "last_analysis_date": ANALYSED, "reputation": -12,
        "tags": ["dga"], "registrar": "Example Registrar, Inc.", "creation_date": CREATED,
        "categories": {"Vendor A": "malware", "Vendor B": "command and control", "Vendor C": "malware"}},
    "cdn.example.org": {
        "last_analysis_stats": _stats(0, 0, 66, 24), "last_analysis_date": ANALYSED, "reputation": 3,
        "registrar": "Example Registrar, Inc.", "creation_date": ANALYSED - 4000 * 86_400,
        "categories": {"Vendor A": "content delivery networks"}},
}

IPS: dict[str, dict[str, Any]] = {
    "8.8.8.8": {
        "last_analysis_stats": _stats(0, 0, 63, 27), "last_analysis_date": ANALYSED, "reputation": 520,
        "asn": 15169, "as_owner": "GOOGLE", "country": "US", "tags": []},
}

PAYLOAD_URL = "http://update-check.example.net/p/stage2.bin"
URLS: dict[str, dict[str, Any]] = {
    base64.urlsafe_b64encode(PAYLOAD_URL.encode()).decode().rstrip("="): {
        "url": PAYLOAD_URL, "last_analysis_stats": _stats(12, 1, 60, 24), "last_analysis_date": ANALYSED,
        "reputation": -5, "tags": [], "categories": {"Vendor A": "malware"}},
}

FILES: dict[str, dict[str, Any]] = {value: attributes for hashes, attributes in _FILES for value in hashes.values()}
THROTTLED = "throttle.example.net"
BROKEN = "broken.example.net"


def lookup(collection: str, key: str) -> dict[str, Any] | None:
    """The attributes of the object VirusTotal would return, or None (404)."""
    table = {"files": FILES, "domains": DOMAINS, "ip_addresses": IPS, "urls": URLS}.get(collection, {})
    return table.get(key)
