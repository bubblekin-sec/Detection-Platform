"""Tools this platform offers to workflows. Each reads or proposes; none approves, writes rules or calls out."""

from datetime import datetime, timedelta

from pydantic import BaseModel, Field
from sqlalchemy import and_, case, exists, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.dashboard.metrics import passed_stage, profile_runs
from app.models import Article, ArticleScore, Source, StageResult
from app.pipeline.run import ACTIVE_STATUSES
from app.profiles.compile import MAX_ARTICLE_CHARS
from app.profiles.seed import latest_version
from workflow_engine import ToolContext, ToolError, ToolRegistry


class ArticleRef(BaseModel):
    article_id: int = Field(ge=1)


class ArticleContent(BaseModel):
    id: int
    title: str
    url: str
    published_at: datetime | None
    text: str  # at most MAX_ARTICLE_CHARS characters, as the pipeline sends to a model
    truncated: bool


MAX_STATS_HOURS = 24 * 30


class ArticleStatsIn(BaseModel):
    hours: int = Field(24, ge=1, le=MAX_STATS_HOURS, description="The window: articles fetched this many hours before the step runs.")
    profile: str = Field("detection", min_length=1, max_length=100, description="The profile whose latest version's scores and threshold are used.")


class ArticleCounts(BaseModel):
    fetched: int
    scored: int  # has a score under the profile's latest version
    unscored: int  # no score under that version yet: neither high nor low priority
    high_priority: int  # score at or above the version's priority threshold
    high_priority_extracted: int  # ... with a run of the profile whose extraction stage passed
    high_priority_not_run: int  # ... with no finished run of the profile: none, queued or running, or cancelled unstarted
    extracted_percent: float | None  # high_priority_extracted / high_priority, one decimal; None when there are none


class SourceCounts(ArticleCounts):
    source: str  # the source's slug
    name: str


class ArticleStats(BaseModel):
    window_start: datetime
    window_end: datetime
    profile: str
    profile_version: int
    priority_threshold: float
    total: ArticleCounts
    by_source: list[SourceCounts]  # sources with articles in the window, most articles first


def _percent(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 1) if whole else None


def article_stats(session: Session, given: ArticleStatsIn) -> ArticleStats:
    """The window ends at the database's now, the clock `fetched_at` is stamped with."""
    now = session.scalar(select(func.now()))
    version = latest_version(session, given.profile)
    if version is None:
        raise ToolError(f"No profile '{given.profile}'.")
    threshold = (version.definition.get("priority") or {}).get("threshold")
    if threshold is None:
        raise ToolError(f"Profile '{given.profile}' version {version.version} has no priority threshold.")
    start = now - timedelta(hours=given.hours)
    runs = profile_runs(version)
    # a run that ended after at least one stage; one cancelled before a worker took it ends with none
    finished = select(runs.c.article_id).where(runs.c.status.not_in(ACTIVE_STATUSES),
                                               exists().where(StageResult.run_id == runs.c.id))
    high = ArticleScore.score >= threshold

    def count(condition) -> object:
        return func.coalesce(func.sum(case((condition, 1), else_=0)), 0)

    rows = session.execute(
        select(Source.slug, Source.name, func.count(Article.id), func.count(ArticleScore.article_id), count(high),
               count(and_(high, Article.id.in_(passed_stage(runs, "extraction")))),
               count(and_(high, Article.id.not_in(finished))))
        .join(Source, Source.id == Article.source_id)
        .outerjoin(ArticleScore, and_(ArticleScore.article_id == Article.id, ArticleScore.profile_version_id == version.id))
        .where(Article.fetched_at > start, Article.fetched_at <= now)
        .group_by(Source.slug, Source.name)
    ).all()
    by_source = sorted(
        (SourceCounts(source=slug, name=name, fetched=fetched, scored=scored, unscored=fetched - scored,
                      high_priority=hp, high_priority_extracted=extracted, high_priority_not_run=not_run,
                      extracted_percent=_percent(extracted, hp))
         for slug, name, fetched, scored, hp, extracted, not_run in rows),
        key=lambda item: (-item.fetched, item.source))
    sums = {field: sum(getattr(item, field) for item in by_source)
            for field in ("fetched", "scored", "unscored", "high_priority", "high_priority_extracted", "high_priority_not_run")}
    total = ArticleCounts(**sums, extracted_percent=_percent(sums["high_priority_extracted"], sums["high_priority"]))
    return ArticleStats(window_start=start, window_end=now, profile=given.profile, profile_version=version.version,
                        priority_threshold=threshold, total=total, by_source=by_source)


def register_tools(registry: ToolRegistry, session_factory: sessionmaker[Session]) -> None:
    @registry.tool(
        name="get_article",
        description=f"One ingested article: title, URL, publication time and text (cut at {MAX_ARTICLE_CHARS} characters).",
        input_model=ArticleRef, output_model=ArticleContent, for_agents=True,
    )
    def get_article(given: ArticleRef, context: ToolContext) -> ArticleContent:
        with session_factory() as session:
            article = session.get(Article, given.article_id)
            if article is None:
                raise ToolError(f"Article {given.article_id} not found.")
            return ArticleContent(id=article.id, title=article.title, url=article.url, published_at=article.published_at,
                                  text=article.content_text[:MAX_ARTICLE_CHARS],
                                  truncated=len(article.content_text) > MAX_ARTICLE_CHARS)

    @registry.tool(
        name="article_stats",
        description=("Counts for the articles fetched in the last `hours` (default 24), in total and by source: fetched, "
                     "scored and unscored under the profile's latest version, high priority (score at or above its "
                     "threshold), high priority and extracted (a run whose extraction stage passed), high priority with "
                     "no finished run, and the extracted percentage. Reads this platform's database only."),
        input_model=ArticleStatsIn, output_model=ArticleStats, for_agents=True,
    )
    def article_stats_tool(given: ArticleStatsIn, context: ToolContext) -> ArticleStats:
        with session_factory() as session:
            return article_stats(session, given)
