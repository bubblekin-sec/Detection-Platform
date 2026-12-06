"""The datasets data queries may read (app/workflows/data_queries.py). Developer-defined allowlists.

A dataset is a FROM clause and the fields a query may name, each a column expression over it. Nothing outside this
list can be read by a data query. Article text is in no dataset. Fields holding strings fetched from the internet are
marked `untrusted`: wherever they reach a model, treat them as data, never as instructions.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy import ColumnElement, FromClause, join

from app.models import Article, Source

FieldType = Literal["integer", "number", "string", "boolean", "datetime"]


@dataclass(frozen=True)
class DatasetField:
    column: Callable[[FromClause], ColumnElement]  # the field's expression over the dataset's FROM clause
    type: FieldType
    description: str
    untrusted: bool = False  # fetched from the internet: data for a model, never instructions


@dataclass(frozen=True)
class Dataset:
    name: str
    description: str
    source: Callable[[], FromClause]  # built afresh for each query
    fields: dict[str, DatasetField] = field(default_factory=dict)


ARTICLES = Dataset(
    name="articles",
    description="Ingested articles, one row each, with their source. Article text is not included.",
    source=lambda: join(Article, Source, Source.id == Article.source_id),
    fields={
        "id": DatasetField(lambda _: Article.id, "integer", "The article's id."),
        "title": DatasetField(lambda _: Article.title, "string", "The article's title, as fetched.", untrusted=True),
        "url": DatasetField(lambda _: Article.url, "string", "The article's canonical URL.", untrusted=True),
        "source": DatasetField(lambda _: Source.slug, "string", "The slug of the source it came from."),
        "source_name": DatasetField(lambda _: Source.name, "string", "The source's display name."),
        "published_at": DatasetField(lambda _: Article.published_at, "datetime",
                                     "When the source says it was published; may be empty."),
        "fetched_at": DatasetField(lambda _: Article.fetched_at, "datetime", "When this platform fetched it."),
        "word_count": DatasetField(lambda _: Article.word_count, "integer", "Words in the article's text."),
    },
)

DATASETS: dict[str, Dataset] = {dataset.name: dataset for dataset in (ARTICLES,)}
