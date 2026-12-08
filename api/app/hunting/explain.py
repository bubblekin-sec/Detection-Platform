"""What a hunting query sends, reads and may return, as a reviewer reads it before saving (assistant authoring 7.2).

Written from the checked document and the settings, so the editor never re-implements a check.
"""

from pydantic import BaseModel

from app.config import Settings
from app.hunting.client import PLATFORM_NAMES
from app.hunting.document import CheckedHuntingQuery
from app.hunting.cleaning import MAX_CELL_CHARS, MAX_OUTPUT_CHARS
from app.hunting.saved import MAX_COLUMNS, platform_row_cap, row_limit, text_sent
from app.workflows.query_explain import Callers


class TableRead(BaseModel):
    name: str
    collected: bool | None  # in Defender's telemetry inventory (TELEMETRY_TABLES); null for XSIAM, which has none


class HuntingExplanation(BaseModel):
    platform: str
    platform_name: str
    sent: str  # the exact text the platform receives: the reviewed query, then the row cap
    tables: list[TableRead]
    columns: list[str]  # catalog columns the text names
    warnings: list[str]
    lookback_hours: int  # sent as the query's time range; the text needs no time filter of its own
    limit: int | None  # the query's own
    row_cap: int  # HUNTING_MAX_ROWS, or the platform's own cap where lower (XSIAM: 999)
    rows: str
    timeout_seconds: float  # HUNTING_TIMEOUT_SECONDS
    notices: list[str]  # what running it means, whatever the text says
    agents_can_call: bool  # always false: a workflow's fixed step is the only caller
    latest_version: int | None  # null for a new query
    used_by: Callers


def explain_hunting_query(checked: CheckedHuntingQuery, settings: Settings, *, latest_version: int | None,
                          used_by: Callers) -> HuntingExplanation:
    query = checked.query
    name = PLATFORM_NAMES[query.platform]
    return HuntingExplanation(
        platform=query.platform, platform_name=name, sent=text_sent(query, settings),
        tables=[TableRead(name=table, collected=table in settings.telemetry_inventory
                          if query.platform == "defender" else None) for table in checked.tables],
        columns=checked.columns, warnings=checked.warnings, lookback_hours=query.lookback_hours, limit=query.limit,
        row_cap=platform_row_cap(query.platform, settings),
        rows=(f"Returns at most {row_limit(query, settings):,} rows and the first {MAX_COLUMNS} columns, each text "
              f"value cut to {MAX_CELL_CHARS:,} characters and {MAX_OUTPUT_CHARS:,} characters in all; the result "
              "says `truncated` when more rows match and `columns_truncated` when columns were left out. "
              "Project only the columns a later step needs."),
        timeout_seconds=settings.hunting_timeout_seconds,
        notices=[
            f"Runs against the live {name} tenant each time a workflow step calls it, and uses "
            + ("its query quota." if query.platform == "defender" else
               "its XQL quota (compute units). A query still running when the step's time is up is not cancelled "
               "and may go on using it."),
            _cap_notice(settings.hunting_max_calls_per_day),
            "Every string it returns is tenant data that an attacker may have written (a file name, a command line, "
            "an email subject). Results are marked untrusted; a later step's model reads them as data.",
            "These checks read names in the text; they don't parse it. Read the query itself before saving.",
            # Until XQL is sent (assistant authoring 7.6.3), which sends exactly the text shown here
            *(["XQL queries are not sent yet: a step that calls this fails until a release runs XQL, which will "
               "send exactly the text shown here, without another review."] if query.platform == "xsiam" else []),
        ],
        agents_can_call=False, latest_version=latest_version, used_by=used_by)


def _cap_notice(limit: int) -> str:
    if limit == 0:
        return ("Calls to security platforms are turned off on this platform (HUNTING_MAX_CALLS_PER_DAY=0): a step "
                "that calls this fails without sending anything.")
    return (f"Every call is recorded, and at most {limit:,} security platform calls a day are sent across all saved "
            "hunting queries and platform reads such as defender_alerts (HUNTING_MAX_CALLS_PER_DAY); a step past that "
            "fails without sending.")
