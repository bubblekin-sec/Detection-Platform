"""The `article_stats` tool: counts for articles fetched in a recent window, called through the tool registry."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import sessionmaker

from app.models import Article, PipelineRun, ProfileVersion, Source, StageResult
from app.pipeline.scoring import score_articles
from app.profiles.seed import latest_version, seed_profiles
from app.workflows import build_registry
from app.workflows.data_queries import run_data_query, validate_data_query
from workflow_engine import ToolContext, ToolError

HIGH = "Operators ran rundll32.exe and powershell.exe, wrote HKLM keys and used certutil.exe for the campaign. " * 6
LOW = "Our community meetup covers industry trends and team best practices. " * 6


@pytest.fixture
def stats(db_session, test_settings):
    registry = build_registry(sessionmaker(db_session.get_bind()), test_settings)
    seed_profiles(db_session)

    def call(**given):
        tool = registry.get("article_stats")
        return tool.run(tool.input_model.model_validate(given), ToolContext(run_id=1, step_id="stats")).model_dump(mode="json")

    return call


def _source(db_session, slug, name):
    source = Source(slug=slug, name=name, url=f"https://{slug}.example.com/", rss_url=f"https://{slug}.example.com/f",
                    active=True, check_frequency_seconds=3600, config={}, origin="user")
    db_session.add(source)
    db_session.flush()
    return source


def _article(db_session, source, n, text, hours_ago):
    item = Article(source_id=source.id, url=f"https://{source.slug}.example.com/{n}", title=f"Article {n}",
                   content_text=text, content_hash=f"h{n}", word_count=50,
                   fetched_at=datetime.now(UTC) - timedelta(hours=hours_ago))
    db_session.add(item)
    db_session.flush()
    return item


def _run(db_session, article, version, status, extraction=None, started=True):
    run = PipelineRun(article_id=article.id, profile_version_id=version.id, status=status, trigger="auto")
    db_session.add(run)
    db_session.flush()
    if not started:  # queued, or cancelled before a worker took it (status failed, no stage results)
        return
    now = datetime.now(UTC)
    db_session.add(StageResult(run_id=run.id, stage="relevance", status="passed", output={}, started_at=now, finished_at=now))
    if extraction:
        db_session.add(StageResult(run_id=run.id, stage="extraction", status=extraction, output={}, started_at=now,
                                   finished_at=now))


def test_an_empty_window_counts_nothing_and_has_no_percentage(stats, db_session):
    _article(db_session, _source(db_session, "old", "Old"), 1, HIGH, hours_ago=30)
    db_session.commit()

    result = stats()

    assert result["total"] == {"fetched": 0, "scored": 0, "unscored": 0, "high_priority": 0,
                               "high_priority_extracted": 0, "high_priority_not_run": 0, "extracted_percent": None}
    assert result["by_source"] == []
    assert result["profile"] == "detection"
    version = latest_version(db_session, "detection")
    assert result["profile_version"] == version.version
    assert result["priority_threshold"] == version.definition["priority"]["threshold"]
    window = datetime.fromisoformat(result["window_end"]) - datetime.fromisoformat(result["window_start"])
    assert window == timedelta(hours=24)


def _mixed_window(db_session) -> ProfileVersion:
    """Eight articles in the last 24 hours over two sources, one outside it, scored under two profile versions."""
    one, two = _source(db_session, "one", "Source One"), _source(db_session, "two", "Source Two")
    extracted = _article(db_session, one, 1, HIGH, hours_ago=1)
    failed = _article(db_session, one, 2, HIGH + " lsass.exe", hours_ago=2)
    queued = _article(db_session, two, 3, HIGH + " a", hours_ago=3)
    low = _article(db_session, two, 4, LOW, hours_ago=4)
    _article(db_session, two, 6, HIGH + " d", hours_ago=6)  # scored only under the older version
    never = _article(db_session, one, 7, HIGH + " e", hours_ago=7)
    cancelled = _article(db_session, one, 8, HIGH + " f", hours_ago=8)
    outside = _article(db_session, one, 9, HIGH + " b", hours_ago=30)
    db_session.commit()
    older = latest_version(db_session, "detection")
    score_articles(db_session, older)
    _article(db_session, two, 5, HIGH + " c", hours_ago=5)  # fetched after scoring: no score at all
    # runs of the older version count: "extracted" is any run of the profile
    _run(db_session, extracted, older, "failed", extraction="failed")  # an earlier failure doesn't hide a later pass
    _run(db_session, extracted, older, "succeeded", extraction="passed")
    _run(db_session, failed, older, "failed", extraction="failed")
    _run(db_session, queued, older, "queued", started=False)
    _run(db_session, cancelled, older, "failed", started=False)
    _run(db_session, outside, older, "succeeded", extraction="passed")
    latest = ProfileVersion(profile_id=older.profile_id, version=older.version + 1, definition=older.definition)
    db_session.add(latest)
    db_session.commit()
    score_articles(db_session, latest, article_ids=[a.id for a in (extracted, failed, queued, low, never, cancelled, outside)])
    return latest


def test_a_mixed_window_is_counted_in_total_and_by_source(stats, db_session):
    latest = _mixed_window(db_session)

    result = stats(hours=24)

    assert result["profile_version"] == latest.version
    assert result["total"] == {"fetched": 8, "scored": 6, "unscored": 2, "high_priority": 5,
                               "high_priority_extracted": 1, "high_priority_not_run": 3, "extracted_percent": 20.0}
    assert result["by_source"] == [
        {"source": "one", "name": "Source One", "fetched": 4, "scored": 4, "unscored": 0, "high_priority": 4,
         "high_priority_extracted": 1, "high_priority_not_run": 2, "extracted_percent": 25.0},
        {"source": "two", "name": "Source Two", "fetched": 4, "scored": 2, "unscored": 2, "high_priority": 1,
         "high_priority_extracted": 0, "high_priority_not_run": 1, "extracted_percent": 0.0},
    ]
    assert stats(hours=48)["total"]["fetched"] == 9


def test_an_unknown_profile_or_window_is_refused(stats, db_session):
    with pytest.raises(ToolError, match="No profile 'nope'"):
        stats(profile="nope")
    with pytest.raises(ValueError):
        stats(hours=0)
    with pytest.raises(ValueError):
        stats(hours=24 * 31)


def _window_query(name, where, aggregates):
    return {"name": name, "description": "x", "dataset": "articles", "profile": "detection",
            "input_schema": {"type": "object", "properties": {"hours": {"type": "integer"}}, "required": ["hours"]},
            "where": [{"field": "fetched_at", "op": "within_hours", "value": "$input.hours"}, *where],
            "group_by": ["source"], "aggregates": aggregates, "order_by": [{"field": "source"}]}


def test_profile_relative_data_query_fields_agree_with_article_stats(stats, db_session, test_settings):
    """Assistant authoring 6.4: a data query can say what article_stats says, from the same definitions."""
    _mixed_window(db_session)
    expected = stats(hours=24)["by_source"]

    everything = run_data_query(db_session, validate_data_query(_window_query("window_all", [], [
        {"name": "fetched", "fn": "count"}, {"name": "scored", "fn": "count_true", "field": "scored"},
        {"name": "high_priority", "fn": "count_true", "field": "high_priority"}])), {"hours": 24}, test_settings)
    high = run_data_query(db_session, validate_data_query(_window_query(
        "window_high", [{"field": "high_priority", "op": "eq", "value": True}],
        [{"name": "extracted", "fn": "count_true", "field": "extracted"},
         {"name": "finished", "fn": "count_true", "field": "finished_run"},
         {"name": "high", "fn": "count"}])), {"hours": 24}, test_settings)

    high_by_source = {row["source"]: row for row in high["rows"]}
    got = [{"source": row["source"], "fetched": row["fetched"], "scored": row["scored"],
            "high_priority": row["high_priority"],
            "high_priority_extracted": high_by_source.get(row["source"], {}).get("extracted", 0),
            "high_priority_not_run": row["high_priority"] - high_by_source.get(row["source"], {}).get("finished", 0)}
           for row in everything["rows"]]
    assert got == [{key: item[key] for key in got[0]} for item in expected]
    reported = stats()
    assert everything["profile"] == {"slug": "detection", "version": reported["profile_version"],
                                     "priority_threshold": reported["priority_threshold"]}
