"""Enrichment tools for workflows: choosing which indicators to look up, and looking them up.

`select_indicators` reads and sends nothing: it turns a list of extracted indicators into the ones a lookup may send
(public, valid, refanged, without duplicates, at most `limit`), and says why each other one was left out. A workflow
wires it between extraction and a `for_each` of lookups, so a long IOC appendix can't fail the loop's item cap or use
up a service's quota.

`virustotal_lookup` sends one indicator to VirusTotal (assistant authoring increment 8). It is not offered to agents
(`for_agents=False`): a person's saved wiring decides what is looked up and how often, so text in an article can't
steer a model into spending the quota or sending other values. The indicator is checked again as `select_indicators`
checks it, whatever wired it; the answer is summarised (counts, reputation, a few names; never the engines' verdicts
or raw JSON), every string cleaned and cut, and marked `untrusted`.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from app.enrichment.calls import LookupLog, looked_up
from app.enrichment.indicators import (INDICATOR_TYPES, Indicator, IndicatorType, Refused, check_indicator,
                                       indicator_type)
from app.enrichment.virustotal import DisabledLookupClient, LookupFailed
from app.hunting.cleaning import clean_text, cut
from workflow_engine import Tool, ToolContext, ToolError, ToolRegistry

SELECT_INDICATORS = "select_indicators"
MAX_ITEMS = 1000
MAX_PICKED = 100  # the engine's for_each item maximum
MAX_LEFT_OUT = 100
MAX_SHOWN = 200  # characters of a left-out value shown


class IndicatorItem(BaseModel):
    """One extracted indicator; other keys (the sentence it came from, say) are ignored."""

    model_config = ConfigDict(extra="ignore")
    type: str = Field(max_length=50)
    value: str = Field(max_length=10_000)


class SelectIndicatorsInput(BaseModel):
    items: list[IndicatorItem] = Field(max_length=MAX_ITEMS, description=(
        "Indicators as extraction writes them: objects with `type` (ip, domain, url, hash; file_path and other types "
        "are left out) and `value`."))
    types: list[IndicatorType] = Field(default=list(INDICATOR_TYPES), min_length=1, max_length=4,
                                       description="The kinds to keep (default all four).")
    limit: int = Field(default=20, ge=1, le=MAX_PICKED, description="At most this many are picked, in the order given.")


class Picked(BaseModel):
    type: IndicatorType
    value: str  # normalised: refanged, lower-case where case doesn't matter


class LeftOut(BaseModel):
    type: str
    value: str  # as given, cut at 200 characters
    reason: str


class SelectIndicatorsOutput(BaseModel):
    indicators: list[Picked]
    left_out: list[LeftOut]  # the first 100
    left_out_count: int


def select_indicators(given: SelectIndicatorsInput, internal_suffixes: tuple[str, ...]) -> SelectIndicatorsOutput:
    picked: list[Picked] = []
    seen: set[tuple[str, str]] = set()
    left_out: list[LeftOut] = []
    left_out_count = 0

    def leave(item: IndicatorItem, reason: str) -> None:
        nonlocal left_out_count
        left_out_count += 1
        if len(left_out) < MAX_LEFT_OUT:
            shown = item.value if len(item.value) <= MAX_SHOWN else item.value[:MAX_SHOWN] + "…"
            left_out.append(LeftOut(type=item.type[:50], value=shown, reason=reason))

    for item in given.items:
        kind = indicator_type(item.type)
        if kind is not None and kind not in given.types:
            leave(item, f"{kind} indicators weren't asked for")
            continue
        try:
            indicator = check_indicator(item.type, item.value, internal_suffixes)
        except Refused as refused:
            leave(item, str(refused))
            continue
        key = (indicator.type, indicator.value)
        if key in seen:
            continue  # the same indicator again, however it was written: not a reason worth listing
        seen.add(key)
        if len(picked) >= given.limit:
            leave(item, f"over the limit of {given.limit}")
            continue
        picked.append(Picked(type=indicator.type, value=indicator.value))
    return SelectIndicatorsOutput(indicators=picked, left_out=left_out, left_out_count=left_out_count)


VIRUSTOTAL_LOOKUP = "virustotal_lookup"
LOOKUP_TOOLS = frozenset({VIRUSTOTAL_LOOKUP})  # tools that send data to an outside service (run_proposals.py)
LOOKUP_TIMEOUT_SECONDS = 20.0
MAX_TAGS = 20
MAX_CATEGORIES = 10
SHORT = 200  # characters of a label, tag or category
LONG = 2000  # characters of a file name or registrar


class LookupClient(Protocol):
    def link(self, indicator: Indicator) -> str: ...
    def lookup(self, indicator: Indicator, *, timeout_seconds: float) -> dict[str, Any] | None: ...


class LookupInput(BaseModel):
    indicator_type: IndicatorType = Field(description="ip, domain, url or hash (MD5, SHA-1 or SHA-256).")
    indicator: str = Field(min_length=1, max_length=2048, description=(
        "The value, as select_indicators gives it (defanged values are refanged). Private addresses, internal names "
        "and URLs with credentials are refused, and nothing is sent."))


class LookupOutput(BaseModel):
    provider: str
    indicator_type: IndicatorType
    indicator: str  # as sent
    found: bool  # False: VirusTotal has no record of it
    malicious: int | None = None  # engines that flagged it, at its last analysis
    suspicious: int | None = None
    harmless: int | None = None
    undetected: int | None = None
    reputation: int | None = None  # VirusTotal's community score
    last_analysis_at: datetime | None = None
    threat_label: str | None = None  # VirusTotal's suggested label (files)
    tags: list[str] = []
    file_type: str | None = None
    size: int | None = None
    meaningful_name: str | None = None
    registrar: str | None = None
    domain_created_at: datetime | None = None
    categories: list[str] = []  # distinct categories vendors gave a domain or URL
    asn: int | None = None
    as_owner: str | None = None
    country: str | None = None
    link: str  # the indicator's page on VirusTotal
    cached: bool = False  # answered from a lookup within LOOKUP_CACHE_HOURS: nothing was sent
    looked_up_at: datetime  # when VirusTotal answered
    untrusted: bool = True  # every string is VirusTotal's data, which anyone can influence


def _text(value: Any, limit: int = SHORT) -> str | None:
    return cut(clean_text(value), limit) or None if isinstance(value, str) else None


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _time(value: Any) -> datetime | None:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 < value < 32_503_680_000:
        return None
    return datetime.fromtimestamp(value, UTC)


def summarise(indicator: Indicator, attributes: dict[str, Any] | None, link: str, now: datetime) -> dict[str, Any]:
    """VirusTotal's answer (its object's attributes, or None for no record) as the tool's output, stored for the cache."""
    base = {"provider": "virustotal", "indicator_type": indicator.type, "indicator": indicator.value, "link": link,
            "looked_up_at": now}
    if attributes is None:
        return LookupOutput(found=False, **base).model_dump(mode="json")
    stats = attributes.get("last_analysis_stats") if isinstance(attributes.get("last_analysis_stats"), dict) else {}
    classification = attributes.get("popular_threat_classification")
    label = classification.get("suggested_threat_label") if isinstance(classification, dict) else None
    tags = attributes.get("tags") if isinstance(attributes.get("tags"), list) else []
    categories = attributes.get("categories") if isinstance(attributes.get("categories"), dict) else {}
    distinct = sorted({text for text in (_text(value) for value in categories.values()) if text})
    output = LookupOutput(
        found=True, malicious=_int(stats.get("malicious")), suspicious=_int(stats.get("suspicious")),
        harmless=_int(stats.get("harmless")), undetected=_int(stats.get("undetected")),
        reputation=_int(attributes.get("reputation")), last_analysis_at=_time(attributes.get("last_analysis_date")),
        threat_label=_text(label), tags=[text for text in (_text(tag) for tag in tags[:MAX_TAGS]) if text],
        file_type=_text(attributes.get("type_description")), size=_int(attributes.get("size")),
        meaningful_name=_text(attributes.get("meaningful_name"), LONG), registrar=_text(attributes.get("registrar"), LONG),
        domain_created_at=_time(attributes.get("creation_date")), categories=distinct[:MAX_CATEGORIES],
        asn=_int(attributes.get("asn")), as_owner=_text(attributes.get("as_owner"), LONG),
        country=_text(attributes.get("country"), 10), **base)
    return output.model_dump(mode="json")


def virustotal_tool(client: LookupClient, calls: LookupLog | None, settings_text: str,
                    internal_suffixes: Callable[[], tuple[str, ...]],
                    clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> Tool:
    def run(given: LookupInput, context: ToolContext) -> LookupOutput:
        try:
            indicator = check_indicator(given.indicator_type, given.indicator, internal_suffixes())
        except Refused as refused:
            raise ToolError(f"Not looked up: {refused}. Nothing was sent.") from None
        try:
            summary, cached = looked_up(
                calls, indicator, lambda: client.lookup(indicator, timeout_seconds=LOOKUP_TIMEOUT_SECONDS),
                lambda answer: summarise(indicator, answer, client.link(indicator), clock()),
                run_id=context.run_id, step_id=context.step_id)
        except LookupFailed as failed:
            raise ToolError(str(failed)) from None
        return LookupOutput.model_validate({**summary, "cached": cached})

    return Tool(name=VIRUSTOTAL_LOOKUP, description=(
        "Looks one indicator up in VirusTotal (an IP, domain, URL, or MD5/SHA-1/SHA-256 hash; use select_indicators "
        "first, then a for_each over its indicators): whether VirusTotal knows it, how many engines flagged it at "
        "its last analysis, its reputation, threat label and tags, and for domains and IPs the registrar, creation "
        f"date, categories, AS and country, with a link to its page. Sends the indicator outside the network; "
        f"{settings_text}. Private addresses and internal names are refused. Not offered to agents. Every string is "
        "VirusTotal's data and untrusted."),
        input_model=LookupInput, output_model=LookupOutput, run=run, for_agents=False)


def register_enrichment_tools(registry: ToolRegistry, internal_suffixes: Callable[[], tuple[str, ...]],
                              lookups: dict[str, LookupClient], calls: LookupLog, settings_text: str) -> None:
    """The enrichment tools. Lookups are sent, and recorded, only through a configured client in `lookups`, which only
    the worker passes (app.enrichment.factory.build_lookup_clients)."""
    client = lookups.get("virustotal")
    registry.register(virustotal_tool(client or DisabledLookupClient(), calls if client is not None else None,
                                      settings_text, internal_suffixes))

    @registry.tool(
        name=SELECT_INDICATORS,
        description=(
            "Picks the indicators a lookup may send from a list of extracted ones (objects with `type` and `value`, "
            "such as extract-iocs' `iocs`): IPs, domains, URLs and MD5/SHA-1/SHA-256 hashes that are valid and public, "
            "refanged, each once, at most `limit` (default 20). Private and reserved addresses, internal and reserved "
            "names, URLs with credentials and file paths are left out, each with the reason. Sends nothing."),
        input_model=SelectIndicatorsInput, output_model=SelectIndicatorsOutput, for_agents=True,
    )
    def select(given: SelectIndicatorsInput, context: ToolContext) -> SelectIndicatorsOutput:
        return select_indicators(given, internal_suffixes())
