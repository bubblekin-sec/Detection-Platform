"""The one place hunting clients are built, and only the worker calls it."""

import ipaddress
import re
from urllib.parse import urlsplit

from app.config import Settings
from app.hunting.client import PlatformClient
from app.hunting.defender import DefenderClient

_TENANT = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,253}[A-Za-z0-9])?")  # it becomes a path segment of the sign-in URL
_DEFENDER = ("hunting_defender_tenant_id", "hunting_defender_client_id", "hunting_defender_client_secret")


class HuntingNotConfigured(Exception):
    """Startup error with an actionable, secret-free message."""


def build_hunting_clients(settings: Settings) -> dict[str, PlatformClient]:
    """A client for each platform that is configured, by platform. A platform left out fails each of its steps
    saying hunting is not configured. Raises HuntingNotConfigured when a platform is half configured."""
    clients: dict[str, PlatformClient] = {}
    given = [name for name in _DEFENDER if getattr(settings, name)]
    if given and len(given) < len(_DEFENDER):
        missing = ", ".join(name.upper() for name in _DEFENDER if name not in given)
        raise HuntingNotConfigured(f"Defender XDR hunting is half configured: set {missing} too, or unset them all.")
    if given:
        if not _TENANT.fullmatch(settings.hunting_defender_tenant_id):
            raise HuntingNotConfigured("HUNTING_DEFENDER_TENANT_ID must be the tenant's id (a GUID) or its domain.")
        graph = _origin(settings.hunting_defender_graph_url, "HUNTING_DEFENDER_GRAPH_URL")
        login = _origin(settings.hunting_defender_login_url, "HUNTING_DEFENDER_LOGIN_URL")
        clients["defender"] = DefenderClient(
            tenant_id=settings.hunting_defender_tenant_id, client_id=settings.hunting_defender_client_id,
            client_secret=settings.hunting_defender_client_secret.get_secret_value(), graph_url=graph, login_url=login)
    return clients


def _origin(url: str, setting: str) -> str:
    """An https origin, or http to this machine or to a single-label name (a compose service or a container app in
    the same environment): the client secret and the token travel to it."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme not in ("https", "http") or not host or parts.path.strip("/") or parts.query or parts.fragment \
            or parts.username or parts.password:
        raise HuntingNotConfigured(f"{setting} must be an origin such as https://graph.microsoft.com, with no path.")
    if parts.scheme == "http" and not (host == "localhost" or "." not in host or _loopback(host)):
        raise HuntingNotConfigured(f"{setting} must use https unless it names this machine or a local service.")
    return f"{parts.scheme}://{parts.netloc}"


def _loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
