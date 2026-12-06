"""The one place hunting clients are built, and only the worker calls it."""

from app.config import Settings
from app.hunting.client import HuntingClient


def build_hunting_clients(settings: Settings) -> dict[str, HuntingClient]:
    """A client for each platform that is configured, by platform. None is yet (assistant authoring 7.3 adds
    Defender XDR), so every saved hunting query fails its step saying hunting is not configured."""
    return {}
