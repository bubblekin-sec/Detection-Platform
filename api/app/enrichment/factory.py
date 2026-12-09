"""The one place lookup clients are built, and only the worker calls it."""

from app.config import Settings
from app.enrichment.virustotal import VirusTotalClient
from app.hunting.transport import fixed_origin


class LookupNotConfigured(Exception):
    """Startup error with an actionable, secret-free message."""


def build_lookup_clients(settings: Settings) -> dict[str, VirusTotalClient]:
    """A client for each lookup service that is configured, by service. A service left out fails each lookup saying it
    is not configured, and sends nothing."""
    clients: dict[str, VirusTotalClient] = {}
    if settings.virustotal_api_key is not None and settings.virustotal_api_key.get_secret_value():
        try:
            origin = fixed_origin(settings.virustotal_url, "VIRUSTOTAL_URL")
        except ValueError as error:
            raise LookupNotConfigured(str(error)) from None
        clients["virustotal"] = VirusTotalClient(url=origin, api_key=settings.virustotal_api_key.get_secret_value())
    return clients
