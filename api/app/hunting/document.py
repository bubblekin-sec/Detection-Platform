"""A hunting query document: the query text a person reviews, and the bounds it runs within.

`{name, description, platform, query, lookback_hours, input_schema?, limit?}`. `lookback_hours` is required and is
sent to the platform as the query's time range, so the bound never depends on finding a time filter in the text.
"""

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.hunting.kql_check import check_hunting_kql
from app.text import lone_surrogates
from app.tool_names import NAME_PATTERN
from workflow_engine import Invalid
from workflow_engine.validation import pydantic_errors

MAX_QUERY_CHARS = 8000
MAX_LOOKBACK_HOURS = 720
NO_INPUTS = {"type": "object", "properties": {}}  # the only input schema accepted until inputs are built


class HuntingQuery(BaseModel):
    # strict: the document a person reviews means exactly what runs
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str = Field(pattern=NAME_PATTERN)
    description: str = Field(min_length=1, max_length=2000)
    platform: Literal["defender", "xsiam"]
    query: str = Field(min_length=1, max_length=MAX_QUERY_CHARS)
    lookback_hours: int = Field(ge=1)
    input_schema: dict[str, Any] = Field(default_factory=lambda: dict(NO_INPUTS))
    limit: int | None = Field(None, ge=1)  # the platform's row cap applies whatever this says


@dataclass
class CheckedHuntingQuery:
    query: HuntingQuery
    tables: list[str] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)  # for the reviewer; they don't stop a save


def check_hunting_query(
    document: Any,
    *,
    assistant: bool = False,
    collected: frozenset[str] | None = None,
    max_lookback_hours: int = MAX_LOOKBACK_HOURS,
) -> CheckedHuntingQuery:
    """The parsed query with what it reads, or Invalid listing every problem as "path: message".

    A column the catalog doesn't have is a warning for a person, who may know a newer column than the snapshot, and
    an error for the assistant (`assistant=True`), which is more likely to have invented it. `collected` is the
    telemetry inventory: a table outside it is a warning.
    """
    if surrogates := lone_surrogates(document):
        raise Invalid(surrogates)
    try:
        query = HuntingQuery.model_validate(document)
    except ValidationError as error:
        raise Invalid(pydantic_errors(error)) from None
    errors: list[str] = []
    warnings: list[str] = []
    if query.lookback_hours > max_lookback_hours:
        errors.append(f"lookback_hours: at most {max_lookback_hours} hours")
    if query.input_schema != NO_INPUTS:
        errors.append("input_schema: hunting queries take no inputs yet")
    if query.platform != "defender":
        errors.append("platform: XSIAM queries can't be checked yet; only 'defender' is available")
        raise Invalid(errors)

    kql = check_hunting_kql(query.query)
    errors.extend(f"query: {problem}" for problem in kql.errors)
    unknown = [
        f"query: {column} is not a column of {', '.join(kql.tables)} in the Defender XDR catalog (a 2024 snapshot); "
        "check the name"
        for column in kql.unknown_columns
        if kql.tables
    ]
    (errors if assistant else warnings).extend(unknown)
    if collected is not None:
        warnings.extend(
            f"query: {table} is not in the telemetry inventory (TELEMETRY_TABLES); it may return nothing"
            for table in kql.tables
            if table not in collected
        )
    if errors:
        raise Invalid(errors)
    return CheckedHuntingQuery(query=query, tables=kql.tables, columns=kql.columns, warnings=warnings)
