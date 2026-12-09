"""Which indicators may leave the network for a lookup, in the form a lookup service takes.

Every value a lookup sends passes `check_indicator` first, whoever wrote it (a model's extraction from an article, a
person's input): a private or reserved address, an internal or reserved name, a URL carrying credentials or naming an
internal host, or anything that isn't plainly one of the four kinds is refused with the reason, and nothing is sent.
The organisation adds its own internal suffixes with LOOKUP_INTERNAL_DOMAINS. Defanged values ("evil[.]com",
"hxxp://") are refanged first, so the same indicator is checked and looked up once however it was written.
"""

import ipaddress
import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

import idna

from app.sources.fetch import is_public_address
from app.text import invisible

IndicatorType = Literal["ip", "domain", "url", "hash"]
INDICATOR_TYPES: tuple[IndicatorType, ...] = ("ip", "domain", "url", "hash")

# Other names extraction may use for the same kinds.
ALIASES: dict[str, IndicatorType] = {
    "ip": "ip", "ipv4": "ip", "ipv6": "ip", "ip_address": "ip",
    "domain": "domain", "hostname": "domain", "fqdn": "domain",
    "url": "url", "uri": "url",
    "hash": "hash", "md5": "hash", "sha1": "hash", "sha256": "hash", "file_hash": "hash",
}

# Names that only mean something inside a network, or are reserved and never public (RFC 2606, 6761, 6762, 8375).
RESERVED_SUFFIXES = ("localhost", "local", "internal", "lan", "home.arpa", "corp", "intranet", "test", "invalid",
                     "example", "localdomain", "arpa")

MAX_URL = 2048
MAX_DOMAIN = 253
LABEL = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")  # fullmatch only: `$` would let a trailing newline in
HEX = re.compile(r"[0-9a-f]+")
NUMBER = re.compile(r"0x[0-9a-f]*|[0-9]+")  # a last label browsers read as part of an IPv4 address (WHATWG URL)
HASH_LENGTHS = {32: "MD5", 40: "SHA-1", 64: "SHA-256"}

DEFANGS = (
    (re.compile(r"\[\.\]|\(\.\)|\{\.\}|\[dot\]|\(dot\)", re.IGNORECASE), "."),
    (re.compile(r"\[:\]"), ":"),
    (re.compile(r"\[://\]"), "://"),
    (re.compile(r"^hxxp", re.IGNORECASE), "http"),
    (re.compile(r"^fxp", re.IGNORECASE), "ftp"),
)


class Refused(ValueError):
    """Why an indicator isn't looked up; the message is shown to people and written in the workflow's output."""


@dataclass(frozen=True)
class Indicator:
    type: IndicatorType
    value: str  # normalised: what is sent and what the cache is keyed on


def refang(value: str) -> str:
    text = value.strip()
    for pattern, replacement in DEFANGS:
        text = pattern.sub(replacement, text)
    return text


def indicator_type(name: str) -> IndicatorType | None:
    return ALIASES.get(name.strip().lower())


def check_indicator(kind: str, value: str, internal_suffixes: tuple[str, ...] = ()) -> Indicator:
    """The indicator as it would be sent, or Refused with the reason. `internal_suffixes` are the organisation's own
    domains (LOOKUP_INTERNAL_DOMAINS), refused like the reserved ones."""
    normalised = indicator_type(kind)
    if normalised is None:
        raise Refused("file paths aren't looked up" if kind.strip().lower() == "file_path"
                      else f"indicators of type '{kind}' aren't looked up")
    text = refang(value)
    if not text:
        raise Refused("empty")
    if any(character.isspace() or ord(character) < 0x20 or invisible(character) for character in text):
        raise Refused("contains spaces, control or invisible characters")
    if normalised == "ip":
        return Indicator("ip", _ip(text))
    if normalised == "domain":
        return Indicator("domain", _domain(text, internal_suffixes))
    if normalised == "url":
        return Indicator("url", _url(text, internal_suffixes))
    return Indicator("hash", _hash(text))


def _ip(text: str) -> str:
    try:
        address = ipaddress.ip_address(text.strip("[]").split("%", 1)[0])  # an IPv6 zone id is local: never sent
    except ValueError:
        raise Refused("not an IP address") from None
    if not is_public_address(str(address)):
        raise Refused("a private or reserved address is never sent")
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped  # ::ffff:8.8.8.8 is 8.8.8.8
    return address.compressed


def _domain(text: str, internal_suffixes: tuple[str, ...]) -> str:
    name = to_ascii(text)
    labels = name.split(".")
    if len(name) > MAX_DOMAIN or not all(LABEL.fullmatch(label) for label in labels):
        raise Refused("not a valid domain name")
    if len(labels) < 2:
        raise Refused("a name without a dot is internal and never sent")
    if NUMBER.fullmatch(labels[-1]):
        raise Refused("not a valid domain name")  # an address written as a name (10.0.0.0x5 is 10.0.0.5 to a browser)
    for suffix in RESERVED_SUFFIXES + internal_suffixes:
        suffix = suffix.lower().strip(".")
        if suffix and (name == suffix or name.endswith("." + suffix)):
            raise Refused("an internal or reserved name is never sent")
    return name


def to_ascii(name: str) -> str:
    """A domain name as DNS has it: lower-case, without a trailing dot, IDNA 2008 with UTS 46 (so faß.de stays
    xn--fa-hia.de, not fass.de, another domain). Raises Refused."""
    try:
        return idna.encode(name.rstrip("."), uts46=True, transitional=False).decode("ascii")
    except (idna.IDNAError, UnicodeError):
        raise Refused("not a valid domain name") from None


def _url(text: str, internal_suffixes: tuple[str, ...]) -> str:
    if "://" not in text and re.match(r"^[A-Za-z0-9.\-\[\]:]+(/|$)", text):
        text = "http://" + text  # extraction often writes "203.0.113.9/a/b.ps1" for a URL; read it as http
    if len(text.encode("utf-8")) > MAX_URL:  # bytes: it is stored and indexed as sent
        raise Refused(f"longer than {MAX_URL} bytes")
    try:
        parts = urlsplit(text)
        host = parts.hostname
        parts.port  # noqa: B018 -- raises on a port out of range
    except ValueError:
        raise Refused("not a valid URL") from None
    if parts.scheme.lower() not in ("http", "https"):
        raise Refused("only http and https URLs are looked up")
    if parts.username is not None or parts.password is not None:
        raise Refused("a URL with a user name or password is never sent")
    if not host:
        raise Refused("not a valid URL")
    if _is_address(host):
        checked = _ip(host)
        checked = f"[{checked}]" if ":" in checked else checked
    else:
        checked = _domain(host, internal_suffixes)
    netloc = checked if parts.port is None else f"{checked}:{parts.port}"
    # The fragment never leaves a browser, so it is dropped (it may hold a token, and would split the cache); the query
    # is kept, as it is part of the indicator.
    return urlunsplit((parts.scheme.lower(), netloc, parts.path, parts.query, ""))


def _is_address(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


def _hash(text: str) -> str:
    value = text.lower()
    if not HEX.fullmatch(value):
        raise Refused("not a hash (hexadecimal)")
    if len(value) == 128:
        raise Refused("SHA-512 hashes aren't looked up")
    if len(value) not in HASH_LENGTHS:
        raise Refused("not an MD5, SHA-1 or SHA-256 hash")
    return value
