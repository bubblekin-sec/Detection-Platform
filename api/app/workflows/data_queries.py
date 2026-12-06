"""Data queries: structured, read-only queries over the allowlisted datasets in app/workflows/datasets.py.

A query is a JSON document (docs/plans/assistant-authoring.md, increment 6): a dataset, an input schema in the skill
schema subset, filters, then either selected fields or grouping with aggregates, an order and a limit. It is compiled
here with SQLAlchemy from the dataset's fields only, so no model writes SQL and nothing outside a dataset can be named.
It runs in a read-only transaction with a statement timeout, and returns at most DATA_QUERY_MAX_ROWS rows.

A query that uses a profile-relative field names the profile (`profile`); the platform looks up its latest version
as the app's own role before switching to the reader role, and the result records the version and threshold used.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import ColumnElement, Interval, bindparam, distinct, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.config import Settings
from app.profiles.seed import latest_version
from app.text import lone_surrogates
from app.tool_names import NAME_PATTERN
from app.workflows.datasets import DATASETS, Dataset, FieldType, ProfileScope, Scope
from workflow_engine import Invalid, ToolError
from workflow_engine.schemas import check_schema, model_from_schema
from workflow_engine.validation import pydantic_errors

MAX_WITHIN_HOURS = 24 * 366
# Created by migration 0018 with SELECT on the datasets' columns only; queries run as it (read_only).
READER_ROLE = "data_query_reader"
_COMPARISONS = {"eq", "ne", "lt", "lte", "gt", "gte"}
_NUMERIC = {"integer", "number"}
# Which input types may feed a field of each type.
_INPUT_FITS: dict[FieldType, set[str]] = {
    "integer": {"integer"}, "number": {"integer", "number"}, "string": {"string"}, "boolean": {"boolean"},
    "datetime": {"string"},
}


# A result column becomes a field of the tool's output model (saved_queries.output_model), so these can't be names.
_RESERVED = frozenset(dir(BaseModel))
_AGGREGATE_TYPES: dict[str, FieldType] = {"sum": "number", "avg": "number"}  # min and max keep the field's type


class _Strict(BaseModel):
    # strict: the document a person reviews means exactly what runs ("10" is not a number, "false" not a boolean)
    model_config = ConfigDict(extra="forbid", strict=True)


class Filter(_Strict):
    field: str
    op: Literal["eq", "ne", "lt", "lte", "gt", "gte", "in", "is_null", "within_hours"]
    value: Any = None  # a literal, or "$input.<name>" for a required input


class Aggregate(_Strict):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")
    fn: Literal["count", "count_distinct", "count_true", "sum", "avg", "min", "max"]
    field: str | None = None  # count alone counts rows


class Order(_Strict):
    field: str
    desc: bool = False


class DataQuery(_Strict):
    name: str = Field(pattern=NAME_PATTERN)
    description: str = Field(min_length=1, max_length=2000)
    dataset: str
    profile: str | None = Field(None, min_length=1, max_length=100)  # whose latest version profile fields use
    input_schema: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})
    where: list[Filter] = Field(default_factory=list, max_length=20)
    select: list[str] = Field(default_factory=list, max_length=50)
    group_by: list[str] = Field(default_factory=list, max_length=5)
    aggregates: list[Aggregate] = Field(default_factory=list, max_length=20)
    order_by: list[Order] = Field(default_factory=list, max_length=5)
    limit: int | None = Field(None, ge=1)  # at most DATA_QUERY_MAX_ROWS apply whatever this says


def validate_data_query(document: Any, datasets: dict[str, Dataset] = DATASETS) -> DataQuery:
    """The parsed query, or Invalid listing every problem as "path: message"."""
    if surrogates := lone_surrogates(document):
        raise Invalid(surrogates)
    try:
        query = DataQuery.model_validate(document)
    except ValidationError as error:
        raise Invalid(pydantic_errors(error)) from None
    dataset = datasets.get(query.dataset)
    if dataset is None:
        raise Invalid([f"dataset: no dataset '{query.dataset}'; available: {', '.join(sorted(datasets))}"])
    errors = check_schema(query.input_schema, "input_schema")
    inputs = None if errors else _required_inputs(query.input_schema)  # None: references can't be checked

    def known(name: str, path: str) -> bool:
        if name in dataset.fields:
            return True
        errors.append(f"{path}: no field '{name}' in dataset '{dataset.name}'; available: {', '.join(dataset.fields)}")
        return False

    for index, item in enumerate(query.where):
        if known(item.field, f"where.{index}.field"):
            errors.extend(_filter_problems(item, dataset.fields[item.field].type, inputs, f"where.{index}.value"))
    if query.select and (query.group_by or query.aggregates):
        errors.append("select: give either select, or group_by and aggregates, not both")
    elif not (query.select or query.group_by or query.aggregates):
        errors.append("select: give select, or group_by and aggregates")
    for index, name in enumerate(query.select):
        known(name, f"select.{index}")
    for index, name in enumerate(query.group_by):
        known(name, f"group_by.{index}")
    seen = set(query.group_by)
    for index, aggregate in enumerate(query.aggregates):
        path = f"aggregates.{index}"
        if aggregate.name in seen:
            errors.append(f"{path}.name: '{aggregate.name}' is already a column of the result")
        elif aggregate.name in _RESERVED or aggregate.name.startswith("model_"):
            errors.append(f"{path}.name: '{aggregate.name}' is reserved; choose another name")
        seen.add(aggregate.name)
        if aggregate.field is None:
            if aggregate.fn != "count":
                errors.append(f"{path}.field: {aggregate.fn} needs a field")
        elif known(aggregate.field, f"{path}.field"):
            kind = dataset.fields[aggregate.field].type
            if aggregate.fn in {"sum", "avg"} and kind not in _NUMERIC:
                errors.append(f"{path}.field: {aggregate.fn} needs a numeric field; '{aggregate.field}' is {kind}")
            elif aggregate.fn == "count_true" and kind != "boolean":
                errors.append(f"{path}.field: count_true needs a boolean field; '{aggregate.field}' is {kind}")
            elif aggregate.fn in {"min", "max"} and kind == "boolean":  # PostgreSQL has neither for boolean
                errors.append(f"{path}.field: {aggregate.fn} doesn't apply to a boolean field; use count_true")
    for index, order in enumerate(query.order_by):
        if query.select:
            known(order.field, f"order_by.{index}.field")
        elif order.field not in seen:
            errors.append(f"order_by.{index}.field: '{order.field}' is neither a grouped field nor an aggregate")
    errors.extend(_profile_problems(query, dataset))
    if not errors:
        try:  # the input model is built when the query runs; fail on save instead
            model_from_schema(query.input_schema, f"{query.name}_input")
        except Exception as error:
            errors.append(f"input_schema: could not be turned into a model ({type(error).__name__})")
    if errors:
        raise Invalid(errors)
    return query


def _profile_problems(query: DataQuery, dataset: Dataset) -> list[str]:
    used = [name for name in fields_used(query) if name in dataset.fields and dataset.fields[name].profile]
    if used and query.profile is None:
        return [f"profile: {', '.join(dict.fromkeys(used))} depend on a profile; name it (for example 'detection')"]
    if query.profile is not None and not used:
        return ["profile: no field of this query depends on a profile; leave profile out"]
    return []


def fields_used(query: DataQuery) -> list[str]:
    """Every dataset field the query reads, in document order with repeats: what it compiles, and what its
    explanation lists (app/workflows/query_explain.py)."""
    # grouped, an order field is a group_by field (already listed) or an aggregate's name, never a dataset field
    return [*(item.field for item in query.where), *query.select, *query.group_by,
            *(aggregate.field for aggregate in query.aggregates if aggregate.field),
            *(order.field for order in query.order_by if query.select)]


def column_types(query: DataQuery, datasets: dict[str, Dataset] = DATASETS) -> dict[str, tuple[FieldType, bool]]:
    """Each column of a validated query's rows, in order, with its type and whether it may be null."""
    dataset = datasets[query.dataset]
    scope = Scope(dataset.source())

    def field(name: str) -> tuple[FieldType, bool]:
        if dataset.fields[name].nullable is not None:  # computed: never built here, as it may need a profile
            return dataset.fields[name].type, dataset.fields[name].nullable
        expression = dataset.fields[name].column(scope)
        column = getattr(expression, "expression", expression)  # an ORM attribute's Column
        return dataset.fields[name].type, getattr(column, "nullable", True)

    if query.select:
        return {name: field(name) for name in query.select}
    types = {name: field(name) for name in query.group_by}
    for aggregate in query.aggregates:
        if aggregate.fn in {"count", "count_distinct", "count_true"}:
            types[aggregate.name] = ("integer", False)
        else:  # null over no rows, or only null values
            types[aggregate.name] = (_AGGREGATE_TYPES.get(aggregate.fn) or field(aggregate.field)[0], True)
    return types


def _required_inputs(schema: dict[str, Any]) -> dict[str, str]:
    required = set(schema.get("required", []))
    return {name: node["type"] for name, node in schema.get("properties", {}).items() if name in required}


def _filter_problems(item: Filter, kind: FieldType, inputs: dict[str, str] | None, path: str) -> list[str]:
    if item.op == "is_null":
        return [] if isinstance(item.value, bool) else [f"{path}: is_null takes true or false"]
    if item.op == "within_hours" and kind != "datetime":
        return [f"{path}: within_hours applies to a datetime field only"]
    if _is_reference(item.value):
        if item.op == "in":
            return [f"{path}: in takes a list of values, not an input"]
        if inputs is None:
            return []
        name = item.value.removeprefix("$input.")
        if name not in inputs:
            return [f"{path}: {item.value} is not a required input"]
        wanted = _NUMERIC if item.op == "within_hours" else _INPUT_FITS[kind]
        return [] if inputs[name] in wanted else [f"{path}: input '{name}' is {inputs[name]}; this needs "
                                                  f"{' or '.join(sorted(wanted))}"]
    if item.op == "within_hours":
        ok = _is_number(item.value) and 0 < item.value <= MAX_WITHIN_HOURS
        return [] if ok else [f"{path}: within_hours takes a number of hours from 0 to {MAX_WITHIN_HOURS}"]
    if item.op == "in":
        if not isinstance(item.value, list) or not 1 <= len(item.value) <= 100:
            return [f"{path}: in takes a list of 1 to 100 values"]
        return [problem for value in item.value for problem in _literal_problems(value, kind, path)][:1]
    return _literal_problems(item.value, kind, path)


def _is_reference(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("$input.")


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _literal_problems(value: Any, kind: FieldType, path: str) -> list[str]:
    fits = {
        "integer": isinstance(value, int) and not isinstance(value, bool),
        "number": _is_number(value),
        "string": isinstance(value, str),
        "boolean": isinstance(value, bool),
        "datetime": isinstance(value, str) and _parse_datetime(value) is not None,
    }[kind]
    wanted = {"integer": "an integer", "number": "a number", "string": "a string", "boolean": "true or false",
              "datetime": "an ISO 8601 date-time"}[kind]
    return [] if fits else [f"{path}: needs {wanted} value"]


def _parse_datetime(value: str) -> datetime | None:
    """An ISO 8601 date-time; without an offset it is UTC, whatever the database session's time zone."""
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def run_data_query(session: Session, query: DataQuery, given: dict[str, Any], settings: Settings,
                   datasets: dict[str, Dataset] = DATASETS) -> dict[str, Any]:
    """Rows of a validated query, as JSON-ready dicts. Raises ToolError for bad input or a query that ran too long.

    `truncated` means DATA_QUERY_MAX_ROWS cut the result; a query's own smaller `limit` never sets it. Without
    `order_by`, which rows a cut keeps is up to the database. `session` must not be in a transaction yet (read_only).
    A query that names a profile also returns `profile`: the slug, version and priority threshold its fields used.
    """
    try:
        values = model_from_schema(query.input_schema, f"{query.name}_input").model_validate(given)
    except ValidationError as error:
        raise ToolError("; ".join(pydantic_errors(error))) from None
    values = values.model_dump(by_alias=True)
    dataset = datasets[query.dataset]
    profile = resolve_profile(session, query.profile) if query.profile else None
    scope = Scope(dataset.source(), profile)
    source = scope.source
    columns = {name: dataset.fields[name].column(scope) for name in dict.fromkeys(fields_used(query))
               if name in dataset.fields}  # only those used: a profile field needs the profile
    if query.select:
        labelled = {name: columns[name].label(name) for name in query.select}
        statement = select(*labelled.values()).select_from(source)
    else:
        labelled = {name: columns[name].label(name) for name in query.group_by}
        for aggregate in query.aggregates:
            labelled[aggregate.name] = _aggregate(aggregate, columns).label(aggregate.name)
        statement = select(*labelled.values()).select_from(source).group_by(*(columns[g] for g in query.group_by))
    for item in query.where:
        statement = statement.where(_condition(item, columns[item.field], dataset.fields[item.field].type, values))
    for order in query.order_by:
        target = labelled.get(order.field) if order.field in labelled else columns[order.field]
        statement = statement.order_by(target.desc() if order.desc else target)
    cap = settings.data_query_max_rows
    fetch = query.limit if query.limit is not None and query.limit <= cap else cap + 1
    with read_only(session, settings.data_query_timeout_seconds):
        try:
            rows = session.execute(statement.limit(fetch)).mappings().all()
        except DBAPIError as error:
            if getattr(error.orig, "sqlstate", None) == "57014":  # query_canceled: the statement timeout
                raise ToolError(f"{query.name} ran longer than {settings.data_query_timeout_seconds:g} s; "
                                "narrow the window or filters") from None
            raise
    result = {"query": query.name, "rows": [{key: _json(value) for key, value in row.items()} for row in rows[:cap]],
              "row_count": min(len(rows), cap), "truncated": len(rows) > cap}
    if profile is not None:
        result["profile"] = {"slug": profile.slug, "version": profile.version, "priority_threshold": profile.threshold}
    return result


def priority_threshold(definition: dict[str, Any]) -> float | None:
    """A profile version's priority threshold, as queries use it and their explanation reports it."""
    return (definition.get("priority") or {}).get("threshold")


def resolve_profile(session: Session, slug: str) -> ProfileScope:
    """The named profile's latest version, read as the app's own role in a transaction of its own: the reader role
    is never granted profile definitions. Leaves the session with no open transaction, as read_only needs."""
    if session.in_transaction():
        raise RuntimeError("run_data_query needs a session with no open transaction")
    try:
        version = latest_version(session, slug)
        if version is None:
            raise ToolError(f"No profile '{slug}'.")
        return ProfileScope(slug=slug, profile_id=version.profile_id, version=version.version, version_id=version.id,
                            threshold=priority_threshold(version.definition))
    finally:
        session.rollback()


def _aggregate(aggregate: Aggregate, columns: dict[str, ColumnElement]) -> ColumnElement:
    if aggregate.field is None:
        return func.count()
    column = columns[aggregate.field]
    if aggregate.fn == "count_true":
        return func.count().filter(column.is_(True))
    return {"count": func.count(column), "count_distinct": func.count(distinct(column)), "sum": func.sum(column),
            "avg": func.avg(column), "min": func.min(column), "max": func.max(column)}[aggregate.fn]


def _condition(item: Filter, column: ColumnElement, kind: FieldType, values: dict[str, Any]) -> ColumnElement:
    value = item.value
    if _is_reference(value):
        value = values[value.removeprefix("$input.")]
    if item.op == "is_null":
        return column.is_(None) if value else column.is_not(None)
    if item.op == "within_hours":
        if not 0 < value <= MAX_WITHIN_HOURS:  # an input's schema may leave it unbounded
            raise ToolError(f"{item.field}: within_hours takes a number of hours from 0 to {MAX_WITHIN_HOURS}")
        return column > func.now() - bindparam(None, timedelta(hours=value), type_=Interval)
    if kind == "datetime":
        parsed = [_parse_datetime(v) for v in (value if isinstance(value, list) else [value])]
        if None in parsed:
            raise ToolError(f"{item.field}: needs an ISO 8601 date-time")
        value = parsed if isinstance(value, list) else parsed[0]
    if item.op == "in":
        return column.in_(value)
    return {"eq": column.__eq__, "ne": column.__ne__, "lt": column.__lt__, "lte": column.__le__,
            "gt": column.__gt__, "gte": column.__ge__}[item.op](value)


def _json(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return value


@contextmanager
def read_only(session: Session, timeout_seconds: float, role: str = READER_ROLE) -> Iterator[None]:
    """A read-only transaction as `role`, with a statement timeout, always rolled back.

    PostgreSQL lets a transaction turn read-only after it has written, so an open transaction is refused here rather
    than silently rolled back with the caller's work in it.
    """
    if session.in_transaction():
        raise RuntimeError("read_only needs a session with no open transaction")
    try:
        session.execute(text("SET TRANSACTION READ ONLY"))
        session.execute(select(func.set_config("statement_timeout", str(max(1, round(timeout_seconds * 1000))), True)))
        try:
            session.execute(select(func.set_config("role", role, True)))  # SET LOCAL ROLE, with the name bound
        except DBAPIError as error:  # never fall back to the app's own role
            if getattr(error.orig, "sqlstate", None) not in {"22023", "42501"}:  # missing, not granted
                raise
            raise ToolError(f"Data queries can't run as the role '{role}' ({error.orig}); run the migrations, and "
                            f"grant it to the database user if the app connects as a different user.") from None
        yield
    finally:
        session.rollback()
