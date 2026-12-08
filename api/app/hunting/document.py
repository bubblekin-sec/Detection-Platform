"""A hunting query document: the query text a person reviews, and the bounds it runs within.

`{name, description, platform, query, lookback_hours, input_schema?, limit?}`. `lookback_hours` is required and is
sent to the platform as the query's time range, so the bound never depends on finding a time filter in the text.
"""

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.hunting.inputs import check_input_schema, neutral_lets
from app.hunting.kql_check import check_hunting_kql
from app.hunting.xql_check import check_hunting_xql
from app.text import lone_surrogates
from app.tool_names import NAME_PATTERN
from workflow_engine import Invalid
from workflow_engine.validation import pydantic_errors

MAX_QUERY_CHARS = 8000
MAX_LOOKBACK_HOURS = 720
NO_INPUTS = {"type": "object", "properties": {}}  # a query that takes no inputs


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

    The text is checked as KQL for Defender XDR and as XQL for XSIAM. A column the catalog doesn't have is a warning
    for a person, who may know a newer column than the catalog, and an error for the assistant (`assistant=True`),
    which is more likely to have invented it. `collected` is Defender's telemetry inventory: a table outside it is a
    warning. XSIAM has no inventory here.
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
    input_errors = check_input_schema(query.input_schema, query.query, query.platform)
    errors.extend(input_errors)
    if query.platform == "xsiam":
        text = check_hunting_xql(query.query)
        unknown = [f"query: {column} is not a field of {', '.join(text.tables)} in the synthetic XSIAM catalog "
                   "(unchecked); check the name" for column in text.unknown_columns if text.tables]
    else:  # with inputs, checked as it will be sent: their let lines, with harmless values, ahead of the text
        text = check_hunting_kql((neutral_lets(query.input_schema) if not input_errors else "") + query.query)
        unknown = [f"query: {column} is not a column of {', '.join(text.tables)} in the Defender XDR catalog "
                   "(a 2024 snapshot); check the name" for column in text.unknown_columns if text.tables]
    errors.extend(f"query: {problem}" for problem in text.errors)
    (errors if assistant else warnings).extend(unknown)
    if collected is not None and query.platform == "defender":
        warnings.extend(
            f"query: {table} is not in the telemetry inventory (TELEMETRY_TABLES); it may return nothing"
            for table in text.tables
            if table not in collected
        )
    if errors:
        raise Invalid(errors)
    return CheckedHuntingQuery(query=query, tables=text.tables, columns=text.columns, warnings=warnings)
