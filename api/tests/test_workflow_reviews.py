"""A person's decision as part of a workflow: the `request_review` tool, its requests and their routes
(app/workflows/reviews.py, review_router.py)."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.models import Article, ReviewRequest, ReviewRequestRun
from app.workflows import build_registry
from tests.helpers import coverage_run
from tests.test_workflow_skills_api import AGENT
from tests.test_workflows_api import article, run_worker_once  # noqa: F401 (the fixture)
from workflow_engine import ToolContext, ToolError
from workflow_engine.store import StepResult

ASKS = {
    "name": "Asks a person",
    "inputs": [{"name": "article_id", "type": "integer"}],
    "limits": {"token_budget": 1000},
    "steps": [
        {"id": "read", "type": "tool", "tool": "get_article", "input": {"article_id": "$input.article_id"}},
        {"id": "ask", "type": "tool", "tool": "request_review", "input": {
            "title": "Elevated risk", "question": "Escalate this article?", "evidence": "$steps.read.output"}},
    ],
}
EACH_HOST = {
    "name": "Asks per host",
    "inputs": [{"name": "hosts", "type": "array"}],
    "limits": {"token_budget": 1000},
    "steps": [{"id": "each", "type": "for_each", "items": "$input.hosts", "steps": [
        {"id": "ask", "type": "tool", "tool": "request_review",
         "input": {"title": "$item", "question": "Isolate this host?", "subject": "$item"}}]}],
}


@pytest.fixture
def tool(db_session, test_settings):
    registry = build_registry(sessionmaker(db_session.get_bind()), test_settings)
    request_review = registry.get("request_review")

    def call(given, *, run, step="ask"):
        return request_review.run(request_review.input_model.model_validate(given), ToolContext(run_id=run, step_id=step))

    return call


def test_a_workflow_that_asks_finishes_and_a_person_decides_once(db_client, article, monkeypatch, test_settings):  # noqa: F811
    assert db_client.put("/api/workflows/asks", json=ASKS).status_code == 201
    queued = db_client.post("/api/workflows/asks/runs", json={"input": {"article_id": article.id}}).json()
    run_worker_once(monkeypatch, test_settings)

    run = db_client.get(f"/api/workflow-runs/{queued['id']}").json()
    assert run["status"] == "succeeded"
    assert run["steps"][-1]["output"] == {"review_id": run["steps"][-1]["output"]["review_id"], "status": "waiting", "created": True}
    assert run["decision"] == {"status": "waiting", "count": 1, "waiting": 1, "decided_by": None, "decided_at": None}
    (request,) = db_client.get("/api/review-requests", params={"run_id": run["id"]}).json()
    assert (request["title"], request["question"], request["evidence"]["title"], request["step_id"], request["status"]) == (
        "Elevated risk", "Escalate this article?", "Synthetic intrusion", "ask", "waiting")
    assert db_client.get("/api/review-requests/counts").json() == {"waiting": 1}
    assert [found["id"] for found in db_client.get("/api/workflow-runs", params={"decision": "waiting"}).json()] == [run["id"]]
    assert db_client.get("/api/workflow-runs", params={"decision": "approved"}).json() == []

    decided = db_client.post(f"/api/review-requests/{request['id']}/decision", json={"decision": "approved", "note": " Seen it. "})
    assert decided.status_code == 200
    assert (decided.json()["status"], decided.json()["note"], decided.json()["decided_by"]) == ("approved", "Seen it.", "local")

    again = db_client.post(f"/api/review-requests/{request['id']}/decision", json={"decision": "rejected"})
    assert again.status_code == 409
    (error,) = again.json()["detail"]["errors"]
    assert error.startswith("Already decided: approved by local at ") and error.endswith("This decision was not saved.")
    assert db_client.get(f"/api/review-requests/{request['id']}").json()["status"] == "approved"

    (listed,) = db_client.get("/api/workflow-runs", params={"decision": "approved"}).json()
    assert (listed["decision"]["status"], listed["decision"]["decided_by"], listed["decision"]["waiting"]) == ("approved", "local", 0)
    assert db_client.get("/api/review-requests/counts").json() == {"waiting": 0}


def test_a_re_run_shows_every_request_of_the_run_it_re_runs_even_those_it_copied(db_client, monkeypatch, test_settings):
    assert db_client.put("/api/workflows/each-host", json=EACH_HOST).status_code == 201
    # The empty title fails its item, so the run ends partly succeeded with two requests.
    first = db_client.post("/api/workflows/each-host/runs", json={"input": {"hosts": ["WS-1", "", "WS-3"]}}).json()
    run_worker_once(monkeypatch, test_settings)
    assert db_client.get(f"/api/workflow-runs/{first['id']}").json()["decision"]["waiting"] == 2

    rerun = db_client.post(f"/api/workflow-runs/{first['id']}/rerun").json()
    assert rerun["decision"] is None
    run_worker_once(monkeypatch, test_settings)

    again = db_client.get(f"/api/workflow-runs/{rerun['id']}").json()
    assert [row["reused_from"] for row in again["steps"] if row["item_key"] in ("0", "2")] == [first["id"], first["id"]]
    assert again["decision"]["count"] == 2
    asked = db_client.get("/api/review-requests", params={"run_id": rerun["id"]}).json()
    assert [request["subject"] for request in asked] == ["WS-1", "WS-3"]
    waiting = [run["id"] for run in db_client.get("/api/workflow-runs", params={"decision": "waiting"}).json()]
    assert waiting == [rerun["id"], first["id"]]


def test_an_unrelated_engine_session_does_not_link_host_reviews(tool, db_session, article):
    source = coverage_run(db_session, article.id)
    request = tool({"title": "Review", "question": "Escalate?"}, run=source)
    retry = coverage_run(db_session, article.id, rerun_of=source)
    with sessionmaker(db_session.get_bind())() as independent:
        independent.add(StepResult(run_id=retry, step_id="ask", position=1, status="succeeded",
                                   output={"review_id": request.review_id}, reused_from=source,
                                   started_at=datetime.now(UTC), tokens_used=0))
        independent.flush()
        assert independent.scalar(select(ReviewRequestRun).where(ReviewRequestRun.run_id == retry)) is None


@pytest.mark.parametrize("only_on_failure", [False, True])
def test_recovered_item_refreshes_or_skips_review(only_on_failure, db_client, db_session, article,
                                                 monkeypatch, test_settings):
    ask = {"id": "ask", "type": "tool", "tool": "request_review",
           "input": {"title": "Findings", "question": "Escalate?", "evidence": "$steps.collect.output"}}
    if only_on_failure:
        ask["when"] = {"value": "$steps.collect.output.failed", "in": [1]}
    workflow = {
        "name": "Collect articles", "inputs": [{"name": "ids", "type": "array"}],
        "limits": {"token_budget": 1000},
        "steps": [{"id": "collect", "type": "for_each", "items": "$input.ids", "steps": [
            {"id": "read", "type": "tool", "tool": "get_article", "input": {"article_id": "$item"}},
        ]}, ask],
    }
    assert db_client.put("/api/workflows/collect-articles", json=workflow).status_code == 201
    missing = article.id + 1
    first = db_client.post("/api/workflows/collect-articles/runs", json={"input": {"ids": [article.id, missing]}}).json()
    run_worker_once(monkeypatch, test_settings)
    (request,) = db_client.get("/api/review-requests", params={"run_id": first["id"]}).json()
    assert request["evidence"]["failed"] == 1
    assert db_client.post(f"/api/review-requests/{request['id']}/decision", json={"decision": "approved"}).is_success
    db_session.add(Article(id=missing, source_id=article.source_id, url="https://s.example.com/b",
                           title="Recovered", content_text="Evidence", content_hash="1" * 64, word_count=1))
    db_session.commit()
    second = db_client.post(f"/api/workflow-runs/{first['id']}/rerun").json()
    run_worker_once(monkeypatch, test_settings)
    result = db_client.get(f"/api/workflow-runs/{second['id']}").json()
    assert result["status"] == "succeeded"
    requests = db_client.get("/api/review-requests", params={"run_id": second["id"]}).json()
    if only_on_failure:
        assert requests == [] and result["decision"] is None
    else:
        (new,) = requests
        assert new["id"] != request["id"] and new["evidence"]["succeeded"] == 2
        assert result["decision"]["status"] == "waiting"
    assert db_client.get(f"/api/workflow-runs/{first['id']}").json()["decision"]["status"] == "approved"


def test_the_decision_filter_follows_each_runs_summary(tool, db_client, db_session, article):  # noqa: F811
    run = coverage_run(db_session, article.id)
    one, two = (tool({"title": "t", "question": "q", "subject": subject}, run=run) for subject in ("a", "b"))
    db_client.post(f"/api/review-requests/{one.review_id}/decision", json={"decision": "approved"})

    def listed(decision):
        return [found["id"] for found in db_client.get("/api/workflow-runs", params={"decision": decision}).json()]

    assert (listed("waiting"), listed("approved")) == ([run], [])  # one still waits
    db_client.post(f"/api/review-requests/{two.review_id}/decision", json={"decision": "rejected"})
    assert (listed("waiting"), listed("approved"), listed("rejected")) == ([], [], [run])  # the latest decision


def test_a_note_loses_characters_that_cannot_be_stored(tool, db_client, db_session, article):  # noqa: F811
    request = tool({"title": "t", "question": "q"}, run=coverage_run(db_session, article.id))
    send = lambda note: db_client.post(f"/api/review-requests/{request.review_id}/decision",  # noqa: E731
                                       content='{"decision": "approved", "note": "%s"}' % note,
                                       headers={"Content-Type": "application/json"})

    half = send("a" + chr(92) + "ud800")  # half a surrogate pair can't be read as text at all
    assert (half.status_code, db_client.get(f"/api/review-requests/{request.review_id}").json()["status"]) == (422, "waiting")
    decided = send("a" + chr(92) + "u0000b")

    assert (decided.status_code, decided.json()["note"]) == (200, "ab")


def test_unknown_requests_are_404_and_a_decision_must_be_approve_or_reject(db_client):
    assert db_client.post("/api/review-requests/999999/decision", json={"decision": "approved"}).status_code == 404
    assert db_client.get("/api/review-requests/999999").status_code == 404
    assert db_client.post("/api/review-requests/1/decision", json={"decision": "maybe"}).status_code == 422
    assert db_client.get("/api/workflow-runs", params={"decision": "maybe"}).status_code == 422


def test_one_request_per_run_chain_step_and_subject_across_a_re_run(tool, db_session, article):  # noqa: F811
    given = {"title": "Elevated risk", "question": "Escalate?", "evidence": [{"host": "WS-1"}]}
    first_run = coverage_run(db_session, article.id)
    first = tool(given, run=first_run)
    rerun = coverage_run(db_session, article.id, rerun_of=first_run)
    from_rerun = tool(given, run=rerun)
    other_subject = tool({**given, "subject": "WS-2"}, run=rerun)
    other_step = tool(given, run=rerun, step="ask_again")
    new_run = tool(given, run=coverage_run(db_session, article.id))

    assert (first.created, from_rerun.created, from_rerun.review_id) == (True, False, first.review_id)
    assert len({first.review_id, other_subject.review_id, other_step.review_id, new_run.review_id}) == 4
    db_session.expire_all()
    request = db_session.get(ReviewRequest, first.review_id)
    assert (request.question, request.run_id, request.origin_run_id) == ("Escalate?", first_run, first_run)
    asked = db_session.scalars(select(ReviewRequestRun.run_id).where(ReviewRequestRun.review_request_id == first.review_id))
    assert sorted(asked) == [first_run, rerun]


@pytest.mark.parametrize("change", [{"title": "New"}, {"question": "New?"}, {"evidence": {"a": 1, "b": 3}}])
def test_changed_material_needs_a_new_decision(change, tool, db_client, db_session, article):
    given = {"title": "Review", "question": "Escalate?", "evidence": {"a": 1, "b": 2}}
    first = coverage_run(db_session, article.id)
    original = tool(given, run=first)
    assert db_client.post(f"/api/review-requests/{original.review_id}/decision", json={"decision": "approved"}).is_success
    second = coverage_run(db_session, article.id, rerun_of=first)
    revised = tool({**given, **change}, run=second)
    assert revised.created and revised.status == "waiting"
    assert db_client.get(f"/api/workflow-runs/{second}").json()["decision"]["status"] == "waiting"
    assert db_client.get(f"/api/workflow-runs/{first}").json()["decision"]["status"] == "approved"
    third = coverage_run(db_session, article.id, rerun_of=second)
    same = {**given, **change}
    same["evidence"] = dict(reversed(list(same["evidence"].items())))
    repeated = tool(same, run=third)
    assert repeated.review_id == revised.review_id


def test_a_re_run_finds_a_decided_request_as_it_was_decided(tool, db_client, db_session, article):  # noqa: F811
    first_run = coverage_run(db_session, article.id)
    first = tool({"title": "t", "question": "q"}, run=first_run)
    db_client.post(f"/api/review-requests/{first.review_id}/decision", json={"decision": "rejected"})

    again = tool({"title": "t", "question": "q"}, run=coverage_run(db_session, article.id, rerun_of=first_run))

    assert (again.review_id, again.status, again.created) == (first.review_id, "rejected", False)


def test_evidence_or_words_that_cannot_be_kept_fail_the_step_with_the_reason(tool, db_session, article):  # noqa: F811
    run = coverage_run(db_session, article.id)
    with pytest.raises(ToolError, match="at most 1,000,000 are kept"):
        tool({"title": "t", "question": "q", "evidence": "x" * 1_000_001}, run=run)
    with pytest.raises(ToolError, match="half of a surrogate pair"):
        tool({"title": "t", "question": "q", "evidence": {"row": "\ud800"}}, run=run)
    with pytest.raises(ToolError, match="evidence.row: holds a NUL character"):
        tool({"title": "t", "question": "q", "evidence": {"row": "a\u0000b"}}, run=run)
    with pytest.raises(ToolError, match="title: is empty once control and invisible characters are removed"):
        tool({"title": "​", "question": "q"}, run=run)
    assert db_session.scalars(select(ReviewRequest)).all() == []


def test_an_agent_skill_cannot_list_request_review(db_client):
    refused = db_client.put("/api/skills/title-finder", json={**AGENT, "allowed_tools": ["request_review"]})

    assert refused.status_code == 422
    (error,) = refused.json()["detail"]["errors"]
    assert error.startswith("allowed_tools.0: 'request_review' is not a tool agents may call")
