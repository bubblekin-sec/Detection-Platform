"""The datasets data queries may read (app/workflows/data_queries.py). Developer-defined allowlists.

A dataset is a FROM clause and the fields a query may name, each a column expression over it. Nothing outside this
list can be read by a data query. Article text is in no dataset. Fields holding strings fetched from the internet, or
written by a model from them, are marked `untrusted`: wherever they reach a model, treat them as data, never as
instructions.

A field marked `profile` is relative to the latest version of the profile the query names (its `profile` key): the
platform looks that version up before the query runs, so the reader role never reads a profile's definition.

Every column a field reads is granted to the reader role by a migration (0018, 0020); a test reads every field as it.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy import ColumnElement, FromClause, case, func, join, select

from app.dashboard.metrics import finished_runs, passed_stage, profile_runs
from app.models import Article, ArticleScore, DetectionRule, PipelineRun, Profile, ProfileVersion, Source, StageResult
from workflow_engine import ToolError

FieldType = Literal["integer", "number", "string", "boolean", "datetime"]


@dataclass(frozen=True)
class ProfileScope:
    """The latest version of the profile a query names, looked up by the platform before the query runs."""
    slug: str
    profile_id: int
    version: int
    version_id: int
    threshold: float | None  # the version's priority.threshold


@dataclass(frozen=True)
class Scope:
    source: FromClause  # the dataset's FROM clause, built for this query
    profile: ProfileScope | None = None  # set when the query names a profile


@dataclass(frozen=True)
class DatasetField:
    column: Callable[[Scope], ColumnElement]  # the field's expression over the query's scope
    type: FieldType
    description: str
    untrusted: bool = False  # fetched from the internet, or model-written from it: data for a model, never instructions
    profile: bool = False  # relative to the profile the query names
    nullable: bool | None = None  # None: the column's own nullability (a computed expression must say)


@dataclass(frozen=True)
class Dataset:
    name: str
    description: str
    source: Callable[[], FromClause]  # built afresh for each query
    fields: dict[str, DatasetField] = field(default_factory=dict)
    row: str = "row"  # what one row is, singular, for the explanation a person reviews ("article")


def _score(scope: Scope) -> ColumnElement:
    return (select(ArticleScore.score)
            .where(ArticleScore.article_id == Article.id, ArticleScore.profile_version_id == scope.profile.version_id)
            .scalar_subquery())


def _high_priority(scope: Scope) -> ColumnElement:
    if scope.profile.threshold is None:
        raise ToolError(f"Profile '{scope.profile.slug}' version {scope.profile.version} has no priority threshold.")
    return _score(scope) >= scope.profile.threshold  # null when unscored: neither high nor low


def _runs(scope: Scope):
    return profile_runs(scope.profile)  # every run of the profile, whatever its version, as the funnel counts them


ARTICLES = Dataset(
    name="articles",
    row="article",
    description=("Ingested articles, one row each, with their source. Article text is not included. Name a profile "
                 "to use the fields relative to its latest version (priority, extraction, runs)."),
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
        "priority_score": DatasetField(_score, "number", "Its priority score under the profile's latest version; "
                                       "empty when it has none yet.", profile=True, nullable=True),
        "scored": DatasetField(lambda scope: _score(scope).is_not(None), "boolean",
                               "Whether it has a priority score under the profile's latest version.",
                               profile=True, nullable=False),
        "high_priority": DatasetField(_high_priority, "boolean",
                                      "Whether its score is at or above the latest version's priority threshold; "
                                      "empty when unscored (neither high nor low).", profile=True, nullable=True),
        "extracted": DatasetField(lambda scope: Article.id.in_(passed_stage(_runs(scope), "extraction")), "boolean",
                                  "Whether a run of the profile (any version) passed its extraction stage.",
                                  profile=True, nullable=False),
        "finished_run": DatasetField(lambda scope: Article.id.in_(finished_runs(_runs(scope))), "boolean",
                                     "Whether a run of the profile (any version) has ended after at least one "
                                     "stage; false while its only runs are queued or running, or were cancelled "
                                     "before starting.", profile=True, nullable=False),
    },
)

STAGES = ("junk_filter", "relevance", "extraction", "rule_generation")  # app/pipeline/run.py, in order


def _stage_status(stage: str) -> Callable[[Scope], ColumnElement]:
    return lambda _: (select(StageResult.status).where(StageResult.run_id == PipelineRun.id, StageResult.stage == stage)
                      .order_by(StageResult.id.desc()).limit(1).scalar_subquery())


def _tokens(column) -> Callable[[Scope], ColumnElement]:
    return lambda _: select(func.sum(column)).where(StageResult.run_id == PipelineRun.id).scalar_subquery()


PIPELINE_RUNS = Dataset(
    name="pipeline_runs",
    row="pipeline run",
    description="Detection pipeline runs, one row each, with the article's source and the profile version it ran.",
    source=lambda: (join(PipelineRun, ProfileVersion, ProfileVersion.id == PipelineRun.profile_version_id)
                    .join(Profile, Profile.id == ProfileVersion.profile_id)
                    .join(Article, Article.id == PipelineRun.article_id)
                    .join(Source, Source.id == Article.source_id)),
    fields={
        "id": DatasetField(lambda _: PipelineRun.id, "integer", "The run's id."),
        "article_id": DatasetField(lambda _: PipelineRun.article_id, "integer", "The article it ran on."),
        "source": DatasetField(lambda _: Source.slug, "string", "The slug of the article's source."),
        "profile": DatasetField(lambda _: Profile.slug, "string", "The slug of the profile it ran."),
        "profile_version": DatasetField(lambda _: ProfileVersion.version, "integer", "The profile version it ran."),
        "status": DatasetField(lambda _: PipelineRun.status, "string",
                               "queued, running, filtered_out, succeeded or failed."),
        "trigger": DatasetField(lambda _: PipelineRun.trigger, "string",
                                "What queued it: manual, batch or auto (the priority gate)."),
        "created_at": DatasetField(lambda _: PipelineRun.created_at, "datetime", "When it was queued."),
        "started_at": DatasetField(lambda _: PipelineRun.started_at, "datetime",
                                   "When a worker started it; empty until then."),
        "finished_at": DatasetField(lambda _: PipelineRun.finished_at, "datetime", "When it ended; empty until then."),
        **{f"{stage}_status": DatasetField(_stage_status(stage), "string",
                                           f"The {stage.replace('_', ' ')} stage's result: passed, filtered or "
                                           "failed; empty when the run never reached it.", nullable=True)
           for stage in STAGES},
        "input_tokens": DatasetField(_tokens(StageResult.input_tokens), "integer",
                                     "Model input tokens over its stages; empty when no stage called a model.",
                                     nullable=True),
        "output_tokens": DatasetField(_tokens(StageResult.output_tokens), "integer",
                                      "Model output tokens over its stages; empty when no stage called a model.",
                                      nullable=True),
    },
)

DETECTION_RULES = Dataset(
    name="detection_rules",
    row="detection rule",
    description=("Detection rules, one row each, with the article and source they came from. Rule bodies, "
                 "rationales and reviewer notes are not included."),
    source=lambda: (join(DetectionRule, Article, Article.id == DetectionRule.article_id)
                    .join(Source, Source.id == Article.source_id)),
    fields={
        "id": DatasetField(lambda _: DetectionRule.id, "string", "The rule's id (also its Sigma id)."),
        "article_id": DatasetField(lambda _: DetectionRule.article_id, "integer", "The article it was written from."),
        "source": DatasetField(lambda _: Source.slug, "string", "The slug of the article's source."),
        "origin": DatasetField(lambda _: case((DetectionRule.run_id.is_not(None), "pipeline"), else_="coverage"),
                               "string", "pipeline (a detection pipeline run) or coverage (drafted for a coverage "
                               "gap by a workflow run).", nullable=False),
        "title": DatasetField(lambda _: DetectionRule.title, "string", "The rule's title, written by a model from the "
                              "article.", untrusted=True),
        "level": DatasetField(lambda _: DetectionRule.level, "string", "The rule's Sigma level, written by a model "
                              "from the article; may be empty.", untrusted=True),
        "status": DatasetField(lambda _: DetectionRule.status, "string", "pending_review, approved or rejected."),
        "created_at": DatasetField(lambda _: DetectionRule.created_at, "datetime", "When it was drafted."),
        "reviewed_at": DatasetField(lambda _: DetectionRule.reviewed_at, "datetime",
                                    "When a person approved or rejected it; empty until then."),
        "duplicate_of": DatasetField(lambda _: DetectionRule.duplicate_of, "string",
                                     "The id of the rule it duplicates; empty when it is not flagged as a duplicate."),
        "duplicate_similarity": DatasetField(lambda _: DetectionRule.duplicate_similarity, "number",
                                             "How similar it is to that rule, from 0 to 1; empty when not flagged."),
    },
)

DATASETS: dict[str, Dataset] = {dataset.name: dataset for dataset in (ARTICLES, PIPELINE_RUNS, DETECTION_RULES)}
