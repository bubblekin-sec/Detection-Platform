"""What a data query reads, returns and may do, in words a reviewer reads before saving it (assistant authoring 6.5).

The editor shows this beside the query's JSON, so the UI never re-implements the compiler: every sentence here is
written from the parsed query and the dataset definitions in app/workflows/datasets.py.
"""

from typing import Any

from pydantic import BaseModel

from app.config import Settings
from app.workflows.data_queries import READER_ROLE, DataQuery, Filter, column_types, fields_used
from app.workflows.datasets import DATASETS, Dataset

_OPS = {"eq": "is", "ne": "is not", "lt": "is less than", "lte": "is at most", "gt": "is more than",
        "gte": "is at least"}
_TIME_OPS = {"lt": "is before", "lte": "is at or before", "gt": "is after", "gte": "is at or after"}


class DatasetOut(BaseModel):
    name: str
    description: str


class FieldRead(BaseModel):
    field: str
    type: str
    description: str
    untrusted: bool  # fetched from the internet, or model-written from it
    profile: bool  # relative to the profile the query names
    returned: bool  # an output column, or aggregated into one; false when only filtered or ordered on


class ProfileOut(BaseModel):
    slug: str
    version: int
    priority_threshold: float | None


class ColumnOut(BaseModel):
    name: str
    type: str
    nullable: bool
    source: str  # where its values come from, in words


class Callers(BaseModel):
    workflows: list[str]  # whose latest version has a tool step naming the query
    skills: list[str]  # whose latest version lists it in allowed_tools


class Explanation(BaseModel):
    dataset: DatasetOut
    reads: list[FieldRead]
    profile: ProfileOut | None
    filters: list[str]
    input_schema: dict[str, Any]
    shape: str
    columns: list[ColumnOut]
    order: str | None
    limit: int | None  # the query's own
    rows: str  # how many rows it returns, and when the result says `truncated`
    no_filters: str | None  # what having no filters means for this query; null when it has filters
    row_cap: int  # DATA_QUERY_MAX_ROWS
    timeout_seconds: float  # DATA_QUERY_TIMEOUT_SECONDS
    role: str
    latest_version: int | None  # null for a new query
    used_by: Callers


def explain(query: DataQuery, settings: Settings, *, profile: ProfileOut | None, latest_version: int | None,
            used_by: Callers, datasets: dict[str, Dataset] = DATASETS) -> Explanation:
    """`query` has passed every save check (saved_queries.check_data_query)."""
    dataset = datasets[query.dataset]
    # a value of the field reaches the rows: selected, grouped, or its lowest or highest (a count is only a number)
    returned = {*query.select, *query.group_by, *(a.field for a in query.aggregates if a.fn in {"min", "max"})}
    reads = [FieldRead(field=name, type=dataset.fields[name].type, description=dataset.fields[name].description,
                       untrusted=dataset.fields[name].untrusted, profile=dataset.fields[name].profile,
                       returned=name in returned) for name in dict.fromkeys(fields_used(query))]
    types = column_types(query, datasets)
    columns = [ColumnOut(name=name, type=kind, nullable=nullable, source=_source(name, query, dataset))
               for name, (kind, nullable) in types.items()]
    return Explanation(
        dataset=DatasetOut(name=dataset.name, description=dataset.description), reads=reads, profile=profile,
        filters=[_filter(item, dataset) for item in query.where], input_schema=query.input_schema,
        shape=_shape(query, dataset), columns=columns, order=_order(query, dataset, types), limit=query.limit,
        rows=_rows(query.limit, settings.data_query_max_rows),
        no_filters=None if query.where else (
            f"None: it reads every {dataset.row} in the dataset" + (
                ", up to the row cap." if query.select else ", and the cap applies to the result rows.")),
        row_cap=settings.data_query_max_rows, timeout_seconds=settings.data_query_timeout_seconds, role=READER_ROLE,
        latest_version=latest_version, used_by=used_by)


def _value(value: Any) -> str:
    if isinstance(value, str) and value.startswith("$input."):
        return f"the input {value.removeprefix('$input.')}"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value) if not isinstance(value, str) else f"'{value}'"


def _filter(item: Filter, dataset: Dataset) -> str:
    kind = dataset.fields[item.field].type
    if item.op == "is_null":
        return f"{item.field} is {'empty' if item.value else 'not empty'}"
    if item.op == "within_hours":
        if isinstance(item.value, str):  # an input
            return f"{item.field} is within the last N hours, where N is {_value(item.value)}"
        return f"{item.field} is within the last {item.value:g} hours"
    if item.op == "in":
        return f"{item.field} is one of {', '.join(_value(v) for v in item.value)}"
    words = _TIME_OPS.get(item.op, _OPS[item.op]) if kind == "datetime" else _OPS[item.op]
    return f"{item.field} {words} {_value(item.value)}"


def _shape(query: DataQuery, dataset: Dataset) -> str:
    if query.select:
        return f"One row per matching {dataset.row}."
    if query.group_by:
        return f"One row per distinct {' and '.join(query.group_by)}, over the matching {dataset.row}s."
    return f"One row of totals over every matching {dataset.row}."


def _source(name: str, query: DataQuery, dataset: Dataset) -> str:
    if name in query.select:
        return "the field"
    if name in query.group_by:
        return "the grouped field"
    aggregate = next(a for a in query.aggregates if a.name == name)
    field = aggregate.field
    timed = field is not None and dataset.fields[field].type == "datetime"
    return {
        "count": f"number of matching {dataset.row}s" if field is None else f"number with {field} not empty",
        "count_distinct": f"number of distinct {field} values",
        "count_true": f"number where {field} is true",
        "sum": f"sum of {field}", "avg": f"average of {field}",
        "min": f"{'earliest' if timed else 'lowest'} {field}", "max": f"{'latest' if timed else 'highest'} {field}",
    }[aggregate.fn]


def _order(query: DataQuery, dataset: Dataset, types: dict[str, tuple[str, bool]]) -> str | None:
    if not query.order_by:
        return None

    def first(name: str, desc: bool) -> str:  # by the result column's type when grouped: max(fetched_at) is a time
        kind = dataset.fields[name].type if query.select else types[name][0]
        return ("newest" if desc else "oldest") if kind == "datetime" else ("highest" if desc else "lowest")

    return "Ordered by " + ", then ".join(f"{o.field}, {first(o.field, o.desc)} first" for o in query.order_by) + "."


def _rows(limit: int | None, cap: int) -> str:
    """As run_data_query applies them: its own limit never sets `truncated`; only the platform cap does."""
    if limit is not None and limit <= cap:
        return f"Returns at most {limit:,} rows, its own limit; `truncated` stays false even when more match."
    if limit is not None:
        return (f"Its limit of {limit:,} is above the platform cap: returns at most {cap:,} rows, and the result "
                "says `truncated` when more match.")
    return f"Returns at most {cap:,} rows, the platform cap; the result says `truncated` when more match."
