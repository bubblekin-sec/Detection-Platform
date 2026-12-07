"""`cli seed-demo` (app/demo.py): the synthetic platform dataset, counted by hand.

In the last 24 hours: Demo Alpha has articles 1, 2, 7 and 8, all high priority (1 extracted after an earlier failed
run; 2 failed extraction, which is a finished run; 7 never run; 8 cancelled before a worker took it, which is not a
finished run); Demo Beta has 3 (high, never run), 4 and 6 (low) and 5 (fetched after scoring, so unscored). Article 9
is 30 hours old.
"""

from datetime import UTC, datetime

from sqlalchemy import func, select

from app import cli, demo
from app.demo import article, seed_demo, source
from app.models import Article, ArticleScore, DetectionRule, PipelineRun, Source
from app.pipeline.auto_queue import auto_queue
from app.pipeline.scoring import score_articles
from app.profiles.seed import latest_version
from app.rules.sync import sync_rules
from tests.test_article_stats import stats  # noqa: F401 (fixture)


def test_the_demo_dataset_counts_as_worked_out_by_hand(stats, db_session):  # noqa: F811
    summary = seed_demo(db_session, datetime.now(UTC))

    result = stats(hours=24)
    assert (summary.sources, summary.articles, summary.runs, summary.rules) == (2, 9, 5, 2)
    assert result["total"] == {"fetched": 8, "scored": 7, "unscored": 1, "high_priority": 5,
                               "high_priority_extracted": 1, "high_priority_not_run": 3, "extracted_percent": 20.0}
    assert result["by_source"] == [
        {"source": "demo-alpha", "name": "Demo Alpha Research", "fetched": 4, "scored": 4, "unscored": 0,
         "high_priority": 4, "high_priority_extracted": 1, "high_priority_not_run": 2, "extracted_percent": 25.0},
        {"source": "demo-beta", "name": "Demo Beta Blog", "fetched": 4, "scored": 3, "unscored": 1,
         "high_priority": 1, "high_priority_extracted": 0, "high_priority_not_run": 1, "extracted_percent": 0.0}]
    assert stats(hours=48)["total"]["fetched"] == 9
    assert sorted(db_session.scalars(select(DetectionRule.status))) == ["pending_review", "rejected"]
    assert not any(db_session.scalars(select(Source.active)))
    assert set(db_session.scalars(select(PipelineRun.trigger))) == {"manual"}
    assert "queued" not in set(db_session.scalars(select(PipelineRun.status)))  # nothing for a worker to take


def test_seeding_again_replaces_only_the_demo_data(db_session, monkeypatch, test_settings, capsys):
    mine = source(db_session, "mine", "My feed", active=True)
    article(db_session, mine, 1, "My own article.", datetime.now(UTC))
    source(db_session, "demo-feed", "A real feed whose slug starts demo-")  # not the demo's: no config mark
    db_session.commit()
    monkeypatch.setenv("DATABASE_URL", test_settings.database_url)
    monkeypatch.chdir("tests")  # no api/.env here

    assert cli.main(["seed-demo"]) == 0
    assert cli.main(["seed-demo"]) == 0

    assert capsys.readouterr().out.splitlines()[-1] == (
        "Demo data: 2 inactive sources, 9 articles, 5 runs, 2 rules (replaced 9 demo articles)")
    db_session.expire_all()
    assert db_session.scalar(select(func.count()).select_from(Article)) == 10
    assert db_session.scalar(select(func.count()).select_from(DetectionRule)) == 2
    assert sorted(db_session.scalars(select(Source.slug))) == ["demo-alpha", "demo-beta", "demo-feed", "mine"]
    mine_article = db_session.scalars(select(Article).where(Article.source_id == mine.id)).one()
    assert db_session.scalar(select(func.count()).select_from(ArticleScore)
                             .where(ArticleScore.article_id == mine_article.id)) == 0  # never scored by the demo


def test_the_demo_stays_out_of_the_auto_queue_cap_and_the_rules_folder(db_session, test_settings, tmp_path):
    now = datetime.now(UTC)
    seed_demo(db_session, now)
    ids = [rule.id for rule in db_session.scalars(select(DetectionRule).order_by(DetectionRule.id))]
    seed_demo(db_session, now)
    assert [rule.id for rule in db_session.scalars(select(DetectionRule).order_by(DetectionRule.id))] == ids

    mine = source(db_session, "mine", "My feed", active=True)
    new = article(db_session, mine, 1, demo.HIGH + " new", now)
    db_session.commit()
    score_articles(db_session, latest_version(db_session, "detection"), article_ids=[new.id])
    queued = auto_queue(db_session, [new.id], test_settings.model_copy(update={"auto_queue_max_per_day": 1}), now=now)
    assert queued.queued == 1  # the demo's runs don't use up the day

    (tmp_path / "rules").mkdir()
    sync_rules(db_session, tmp_path / "rules")
    assert [path.name for path in (tmp_path / "rules").iterdir() if path.suffix == ".yml"] == []
