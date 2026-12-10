"""Workflow triggers on this platform: fetch fires new-article triggers for articles the priority gate lets through, and
the worker fires schedules."""

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.main import create_app
from app.models import ArticleScore
from app.workflows import build_registry
from app.workflows.triggers import fire_new_article_triggers, fire_schedules
from app.pipeline.scoring import score_articles
from app.profiles.seed import latest_version
from tests.test_auto_queue import HIGH, LOW, add_article, fetcher, source  # noqa: F401 (fixtures: feed, scored source)
from tests.test_workflows_api import article, run_worker_once  # noqa: F401
from workflow_engine.store import Run, TriggerFire
from workflow_engine.store import latest_version as latest_workflow
from workflow_engine.triggers import fire_trigger

ON_ARTICLE = {
    "name": "Article on arrival",
    "trigger": {"type": "new_article", "input": "article_id"},
    "inputs": [{"name": "article_id", "type": "integer"}],
    "limits": {"token_budget": 1000},
    "steps": [{"id": "read", "type": "tool", "tool": "get_article", "input": {"article_id": "$input.article_id"}}],
}


def workflow_runs(db_session) -> list[Run]:
    db_session.expire_all()
    return list(db_session.scalars(select(Run).order_by(Run.id)))


@pytest.fixture
def app_client(test_settings, db_session, fetcher):  # noqa: F811
    with TestClient(create_app(test_settings, fetcher=fetcher)) as client:
        yield client


def test_fetch_queues_a_triggered_run_for_each_article_the_gate_lets_through(app_client, db_session, source):  # noqa: F811
    assert app_client.put("/api/workflows/on-arrival", json=ON_ARTICLE).status_code == 201

    summary = app_client.post(f"/api/sources/{source.id}/fetch").json()

    scores = {row.article_id: row.score for row in db_session.scalars(select(ArticleScore))}
    above = {article_id for article_id, score in scores.items() if score >= 37.5}
    runs = workflow_runs(db_session)
    assert above
    assert {run.input["article_id"] for run in runs} == above
    assert {run.started_by for run in runs} == {"trigger"}
    assert summary["workflow_runs"] == len(above)
    shown = app_client.get(f"/api/workflow-runs/{runs[0].id}").json()["trigger"]
    assert (shown["type"], shown["key"]) == ("new_article", f"article:{runs[0].input['article_id']}")
    listed = app_client.get("/api/workflow-runs", params={"workflow": "on-arrival"}).json()
    assert {run["trigger"]["type"] for run in listed} == {"new_article"}


def test_an_article_below_every_threshold_fires_nothing(
        db_session, source, test_settings, migrated_engine, app_client):  # noqa: F811
    app_client.put("/api/workflows/on-arrival", json=ON_ARTICLE)
    low = add_article(db_session, source, "Community meetup", LOW, 1)
    high = add_article(db_session, source, "Intrusion report", HIGH, 2)
    score_articles(db_session, latest_version(db_session, "detection"), article_ids=[low.id, high.id])
    capped = test_settings.model_copy(update={"workflow_triggered_runs_max_per_day": 1})

    queued = fire_new_article_triggers(db_session, [low.id, high.id], build_registry(sessionmaker(migrated_engine), capped),
                                       capped)

    assert queued == 1
    assert [run.input for run in workflow_runs(db_session)] == [{"article_id": high.id}]
    assert [fire.fire_key for fire in db_session.scalars(select(TriggerFire))] == [f"article:{high.id}"]


def test_firing_again_for_the_same_articles_queues_nothing_more(app_client, db_session, source, test_settings,  # noqa: F811
                                                               migrated_engine):
    app_client.put("/api/workflows/on-arrival", json=ON_ARTICLE)
    app_client.post(f"/api/sources/{source.id}/fetch")
    before = len(workflow_runs(db_session))
    registry = build_registry(sessionmaker(migrated_engine), test_settings)
    ids = list(db_session.scalars(select(ArticleScore.article_id)))

    assert fire_new_article_triggers(db_session, ids, registry, test_settings) == 0
    assert len(workflow_runs(db_session)) == before > 0


def test_a_manual_workflow_or_triggers_turned_off_queue_nothing(test_settings, db_session, source, fetcher):  # noqa: F811
    off = test_settings.model_copy(update={"workflow_triggered_runs_max_per_day": 0})
    with TestClient(create_app(off, fetcher=fetcher)) as client:
        client.put("/api/workflows/on-arrival", json=ON_ARTICLE)
        client.put("/api/workflows/by-hand", json={**ON_ARTICLE, "trigger": {"type": "manual"}})
        assert client.post(f"/api/sources/{source.id}/fetch").json()["workflow_runs"] == 0

    assert workflow_runs(db_session) == []


def test_a_trigger_failure_never_fails_the_fetch(app_client, db_session, source, monkeypatch):  # noqa: F811
    from app.sources import ingest

    def broken(*args, **kwargs):
        raise RuntimeError("trigger bug")

    monkeypatch.setattr(ingest, "fire_new_article_triggers", broken)
    app_client.put("/api/workflows/on-arrival", json=ON_ARTICLE)

    response = app_client.post(f"/api/sources/{source.id}/fetch")

    assert response.status_code == 200
    assert (response.json()["new"], response.json()["workflow_runs"]) == (2, 0)


def test_the_worker_fires_a_due_schedule_and_runs_it(db_client, article, monkeypatch, test_settings, db_session):  # noqa: F811
    scheduled = {**ON_ARTICLE, "trigger": {"type": "schedule", "daily_at": "00:00", "input": {"article_id": article.id}}}
    assert db_client.put("/api/workflows/daily", json=scheduled).status_code == 201

    run_worker_once(monkeypatch, test_settings)

    [run] = workflow_runs(db_session)
    assert (run.status, run.input) == ("succeeded", {"article_id": article.id})
    fire = db_session.scalars(select(TriggerFire)).one()
    assert fire.fire_key == f"schedule:{datetime.now(UTC).date().isoformat()}"


def test_the_assistant_s_daily_cap_also_holds_for_its_triggered_runs(db_client, article, test_settings, db_session,  # noqa: F811
                                                                    migrated_engine):
    off = test_settings.model_copy(update={"assistant_max_messages_per_day": 0})
    scheduled = {**ON_ARTICLE, "trigger": {"type": "schedule", "daily_at": "00:00", "input": {"article_id": article.id}}}
    db_client.put("/api/workflows/assistant", json=scheduled)

    assert fire_schedules(db_session, build_registry(sessionmaker(migrated_engine), off), off) == 0
    fire = db_session.scalars(select(TriggerFire)).one()
    assert (fire.status, fire.detail) == ("skipped", "The assistant is turned off on this platform "
                                                     "(ASSISTANT_MAX_MESSAGES_PER_DAY=0).")


def test_export_workflows_writes_the_library_and_exits_1_on_a_conflict_and_2_on_a_missing_folder(
        db_client, tmp_path, monkeypatch, test_settings):
    from app import cli

    monkeypatch.setenv("DATABASE_URL", test_settings.database_url)
    db_client.put("/api/workflows/on-arrival", json=ON_ARTICLE)

    assert cli.main(["export-workflows", "--dir", str(tmp_path)]) == 0
    exported = tmp_path / "workflows" / "on-arrival.json"
    assert db_client.put("/api/workflows/on-arrival", content=exported.read_bytes(),
                         headers={"content-type": "application/json"}).status_code == 200  # unchanged: no new version
    exported.write_text("{}\n", encoding="utf-8")
    db_client.put("/api/workflows/on-arrival", json={**ON_ARTICLE, "name": "Renamed"})

    assert cli.main(["export-workflows", "--dir", str(tmp_path)]) == 1
    assert cli.main(["export-workflows", "--dir", str(tmp_path / "missing")]) == 2


def test_a_schedule_failure_never_stops_the_worker(db_client, article, monkeypatch, test_settings, db_session):  # noqa: F811
    from app import worker

    def broken(*args, **kwargs):
        raise RuntimeError("schedule bug")

    monkeypatch.setattr(worker, "fire_schedules", broken)
    db_client.put("/api/workflows/by-hand", json={**ON_ARTICLE, "trigger": {"type": "manual"}})
    queued = db_client.post("/api/workflows/by-hand/runs", json={"input": {"article_id": article.id}}).json()

    run_worker_once(monkeypatch, test_settings)

    assert db_client.get(f"/api/workflow-runs/{queued['id']}").json()["status"] == "succeeded"


def test_cli_fetch_still_stores_articles_when_the_workflow_registry_cannot_be_built(
        db_session, source, fetcher, monkeypatch, test_settings, capsys):  # noqa: F811
    from app import cli

    monkeypatch.setenv("DATABASE_URL", test_settings.database_url)
    monkeypatch.setenv("WORKFLOW_CATALOG_PATH", "missing-catalog.json")
    monkeypatch.setattr(fetcher, "close", lambda: None, raising=False)  # the real fetcher's, which the CLI calls
    monkeypatch.setattr(cli, "build_fetcher", lambda settings: fetcher)

    assert cli.main(["fetch", "--source", source.slug]) == 0

    assert "Workflow triggers are off for this fetch" in capsys.readouterr().err
    assert len(list(db_session.scalars(select(ArticleScore)))) == 2


def test_runs_queued_before_a_trigger_failure_are_still_counted(app_client, db_session, source, monkeypatch):  # noqa: F811
    from app.workflows import triggers

    real, calls = triggers.fire_trigger, []

    def fails_second_time(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("trigger bug")
        return real(*args, **kwargs)

    monkeypatch.setattr(triggers, "fire_trigger", fails_second_time)
    app_client.put("/api/workflows/on-arrival", json=ON_ARTICLE)

    summary = app_client.post(f"/api/sources/{source.id}/fetch").json()

    assert summary["workflow_runs"] == len(workflow_runs(db_session)) == 1


def test_fires_that_started_no_run_are_listed_with_the_reason(db_client, article, test_settings, db_session,  # noqa: F811
                                                             migrated_engine):
    db_client.put("/api/workflows/on-arrival", json=ON_ARTICLE)
    capped = test_settings.model_copy(update={"workflow_triggered_runs_max_per_day": 1})
    registry = build_registry(sessionmaker(migrated_engine), capped)
    version = latest_workflow(db_session, "workflow", "on-arrival")
    for key in ("article:999999", f"article:{article.id}"):
        fire_trigger(db_session, version, key, {"article_id": int(key.split(":")[1])}, registry=registry, max_budget=1000,
                     max_per_day=1, now=datetime.now(UTC))

    every = db_client.get("/api/workflows/on-arrival/trigger-fires").json()
    [held] = db_client.get("/api/workflows/on-arrival/trigger-fires", params={"started": False}).json()

    assert [(fire["status"], fire["run_id"] is None) for fire in every] == [("deferred", True), ("queued", False)]
    assert (held["key"], held["article_title"]) == (f"article:{article.id}", article.title)
    assert held["detail"] == "This workflow's 1 triggered runs for today are used up."
    assert db_client.get("/api/workflows/nobody/trigger-fires").status_code == 404


def test_import_workflows_previews_then_saves_and_says_what_starts_by_itself(
        db_client, tmp_path, monkeypatch, test_settings, capsys):
    from app import cli

    monkeypatch.setenv("DATABASE_URL", test_settings.database_url)
    (tmp_path / "workflows").mkdir()
    file = tmp_path / "workflows" / "on-arrival.json"
    file.write_text(json.dumps({**ON_ARTICLE, "slug": "on-arrival"}), encoding="utf-8")
    command = ["import-workflows", "--dir", str(tmp_path)]

    assert cli.main(command) == 0
    assert "new     workflows/on-arrival.json: new, v1; starts by itself (new_article)" in capsys.readouterr().out
    assert db_client.get("/api/workflows/on-arrival").status_code == 404

    assert cli.main([*command, "--save"]) == 0
    assert db_client.get("/api/workflows/on-arrival").json()["version"] == 1

    file.write_text(json.dumps({**ON_ARTICLE, "slug": "on-arrival", "steps": []}), encoding="utf-8")
    assert cli.main([*command, "--save"]) == 1
    assert "Nothing was saved." in capsys.readouterr().err
    assert cli.main([*command, "nobody"]) == 2
