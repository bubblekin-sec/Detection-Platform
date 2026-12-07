"""A synthetic platform dataset for trying data queries, article_stats and the workflows that use them by hand
(`cli seed-demo`, assistant authoring decision 28), and the builders it is made with, which the tests use too.

Everything it writes hangs off inactive sources marked `{"demo": true}` in their config, with slugs starting `demo-`,
so fetching never touches them and running it again replaces only what it wrote. Articles are dated relative to now,
so "the last 24 hours" means something; the counts are in tests/test_demo.py, worked out by hand.

It stays out of the platform's own flows: no run is left queued (a worker would take it and call the model), runs
are `manual` (the auto-queue cap counts `auto` ones), no rule is approved (sync-rules and the export take every
approved rule), and the rules detect a made-up image name, so no real rule is flagged as their duplicate. Approve a
demo rule by hand and it is exported like any other; `cli queue-runs` without `--source` also picks the demo's
unrun articles. Not atomic: a failure part way leaves a partial dataset, which running it again replaces.
"""

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import Article, DetectionRule, PipelineRun, ProfileVersion, Source, StageResult
from app.pipeline.scoring import score_articles
from app.profiles.seed import latest_version, seed_profiles

PREFIX = "demo-"
PROFILE = "detection"
# Text the detection profile scores high (process, registry and tool names) or low (none of them).
HIGH = "Operators ran rundll32.exe and powershell.exe, wrote HKLM keys and used certutil.exe for the campaign. " * 6
LOW = "Our community meetup covers industry trends and team best practices. " * 6


def source(session: Session, slug: str, name: str, *, active: bool = False, demo: bool = False) -> Source:
    item = Source(slug=slug, name=name, url=f"https://{slug}.example.com/", rss_url=f"https://{slug}.example.com/f",
                  active=active, check_frequency_seconds=3600, config={"demo": True} if demo else {}, origin="user")
    session.add(item)
    session.flush()
    return item


def article(session: Session, of: Source, n: int, text: str, fetched_at: datetime, title: str | None = None) -> Article:
    item = Article(source_id=of.id, url=f"https://{of.slug}.example.com/{n}", title=title or f"Article {n}",
                   content_text=text, content_hash=hashlib.sha256(f"{of.slug}/{n}/{text}".encode()).hexdigest(),
                   word_count=len(text.split()), fetched_at=fetched_at)
    session.add(item)
    session.flush()
    return item


def pipeline_run(session: Session, of: Article, version: ProfileVersion, status: str, at: datetime, *,
                 extraction: str | None = None, started: bool = True) -> PipelineRun:
    """A run in `status`. Not started: queued, or cancelled before a worker took it (failed, no stage results).
    Started: relevance passed, then the extraction result given, if any."""
    run = PipelineRun(article_id=of.id, profile_version_id=version.id, status=status, trigger="manual", created_at=at,
                      started_at=at if started else None,
                      finished_at=at if status in ("succeeded", "failed") else None)
    session.add(run)
    session.flush()
    if started:
        session.add(StageResult(run_id=run.id, stage="relevance", status="passed", output={}, started_at=at,
                                finished_at=at))
        if extraction:
            session.add(StageResult(run_id=run.id, stage="extraction", status=extraction, output={}, started_at=at,
                                    finished_at=at))
        session.flush()
    return run


def rule(session: Session, of: PipelineRun, key: str, n: int, title: str, status: str, at: datetime) -> DetectionRule:
    """A rule from `of`, its id derived from `key` so it is the same every time the same data is built."""
    rule_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://demo.example.com/rules/{key}/{n}"))
    image = f"demo-tool-{key.replace('/', '-')}-{n}.exe"  # matches no real rule's values
    sigma = (f"title: {title}\nid: {rule_id}\nstatus: experimental\nlogsource:\n  product: windows\n"
             f"  category: process_creation\ndetection:\n  selection:\n    Image|endswith: '\\{image}'\n"
             "  condition: selection\nlevel: medium\n")
    item = DetectionRule(id=rule_id, run_id=of.id, article_id=of.article_id, position=n,
                         group_key={"platform": "windows", "telemetry_category": "process_creation"}, title=title,
                         level="medium", sigma_yaml=sigma, sigma_hash=hashlib.sha256(sigma.encode()).hexdigest(),
                         status=status, reviewed_at=at if status != "pending_review" else None, created_at=at)
    session.add(item)
    session.flush()
    return item


@dataclass
class DemoSummary:
    sources: int
    articles: int
    runs: int
    rules: int
    removed_articles: int


def _demo_sources():
    return select(Source.id).where(Source.slug.startswith(PREFIX), Source.config["demo"].as_boolean().is_(True))


def remove_demo(session: Session) -> int:
    """Delete everything hanging off the demo's own sources (a `demo-` slug and the config mark); the number of
    articles removed."""
    sources = _demo_sources()
    articles = select(Article.id).where(Article.source_id.in_(sources))
    removed = len(session.scalars(articles).all())
    session.execute(delete(DetectionRule).where(DetectionRule.article_id.in_(articles)))
    session.execute(delete(PipelineRun).where(PipelineRun.article_id.in_(articles)))  # stage results cascade
    session.execute(delete(Article).where(Article.id.in_(articles)))  # scores cascade
    session.execute(delete(Source).where(Source.id.in_(sources)))
    return removed


def seed_demo(session: Session, now: datetime) -> DemoSummary:
    """Replace the demo dataset: two inactive sources, nine articles over the last 30 hours, runs in every finished
    state and one cancelled before a worker took it, two rules (pending and rejected). Scored under the latest
    `detection` profile version, which is seeded only when there is none. Commits."""
    if latest_version(session, PROFILE) is None:
        seed_profiles(session)
    version = latest_version(session, PROFILE)
    if "priority" not in version.definition:
        raise ValueError(f"The latest '{PROFILE}' profile version has no priority settings to score the demo with.")
    removed = remove_demo(session)

    def ago(hours: float) -> datetime:
        return now - timedelta(hours=hours)

    alpha = source(session, f"{PREFIX}alpha", "Demo Alpha Research", demo=True)
    beta = source(session, f"{PREFIX}beta", "Demo Beta Blog", demo=True)
    extracted = article(session, alpha, 1, HIGH, ago(1), "Rundll32 and certutil in a finance intrusion")
    failed = article(session, alpha, 2, HIGH + " lsass.exe", ago(2), "LSASS dumping seen again")
    article(session, beta, 3, HIGH + " a", ago(3), "A PowerShell loader")  # never run, like article 7
    article(session, beta, 4, LOW, ago(4), "Meetup notes")
    article(session, beta, 6, LOW + " b", ago(6), "Team news")
    article(session, alpha, 7, HIGH + " e", ago(7), "Registry run keys for persistence")
    cancelled = article(session, alpha, 8, HIGH + " f", ago(8), "Scheduled tasks and certutil")
    older = article(session, alpha, 9, HIGH + " c", ago(30), "Last week's intrusion")
    session.commit()
    demo_articles = select(Article.id).where(Article.source_id.in_(_demo_sources()))
    score_articles(session, version, article_ids=session.scalars(demo_articles).all())  # never anyone else's
    article(session, beta, 5, HIGH + " d", ago(5), "Fetched after scoring")  # left unscored on purpose

    pipeline_run(session, extracted, version, "failed", ago(1), extraction="failed")  # a pass after a failure
    passed = pipeline_run(session, extracted, version, "succeeded", ago(0.5), extraction="passed")
    pipeline_run(session, failed, version, "failed", ago(1.5), extraction="failed")
    pipeline_run(session, cancelled, version, "failed", ago(7.5), started=False)
    last_week = pipeline_run(session, older, version, "succeeded", ago(29), extraction="passed")
    rule(session, passed, "alpha/1", 0, "Rundll32 launched from an Office macro", "pending_review", ago(0.4))
    rule(session, last_week, "alpha/9", 0, "Encoded PowerShell from a script host", "rejected", ago(28))
    session.commit()
    return DemoSummary(sources=2, articles=9, runs=5, rules=2, removed_articles=removed)
