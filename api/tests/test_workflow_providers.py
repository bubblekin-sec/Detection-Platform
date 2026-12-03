"""The same workflows on both providers: the seeded coverage workflow (skills only) and an agent step, each run by the
real worker through the real client of each provider, against canned API responses (no network, no key).

This proves the adapters, not a model: what a real OpenAI-compatible deployment does with these prompts and strict
schemas is only checked by a run against one.
"""

import json
from pathlib import Path

import httpx2
import pytest
from sqlalchemy import select

from app import worker
from app.llm.anthropic_client import AnthropicLLMClient
from app.llm.openai_client import OpenAILLMClient
from app.models import DetectionRule
from tests.test_workflow_coverage_api import BEHAVIOURS, WEVTUTIL, judged, lantern  # noqa: F401  (fixture)
from tests.test_workflow_skills_api import AGENT, seed
from tests.test_workflows_api import run_worker_once

SEED = Path(__file__).parent.parent / "app" / "workflows" / "seed"
INSTRUCTIONS = {path.name.removesuffix(".skill.json"): json.loads(path.read_text(encoding="utf-8"))["instructions"]
                for path in SEED.glob("*.skill.json")}


def coverage_answer(system: str, user: str) -> dict:
    """What a model would answer for each seeded skill, picked by the skill's instructions in the system prompt."""
    if INSTRUCTIONS["extract-behaviours"] in system:
        return BEHAVIOURS
    if INSTRUCTIONS["judge-coverage"] in system:
        if "rundll32" in user:
            return judged("covered", ("DET-0005", "full"))
        if "certutil" in user:
            return judged("partially_covered", ("DET-0008", "partial"))
        return judged("not_covered", reason="Nothing watches wevtutil.")
    if INSTRUCTIONS["draft-sigma-rule"] in system:
        return WEVTUTIL
    raise AssertionError("unexpected prompt")


def agent_reply(body: dict, article_id: int) -> dict | tuple[str, dict]:
    """The title finder: look the article up once, then answer. A tuple is a tool call: (tool, arguments)."""
    looked_up = any(message.get("role") == "tool" or (
        isinstance(message.get("content"), list) and any(block.get("type") == "tool_result" for block in message["content"]))
        for message in body["messages"])
    return {"summary": "Lantern Moth"} if looked_up else ("get_article", {"article_id": article_id})


def anthropic_client(answer) -> AnthropicLLMClient:
    def handler(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        user = json.dumps(body["messages"])
        reply = answer(body, body["system"], user)
        called = isinstance(reply, tuple)
        content = ([{"type": "tool_use", "id": "toolu_1", "name": reply[0], "input": reply[1]}] if called else
                   [{"type": "text", "text": json.dumps(reply)}])
        return httpx2.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": body["model"], "content": content,
            "stop_reason": "tool_use" if called else "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 1000, "output_tokens": 100, "cache_read_input_tokens": 0}})

    return AnthropicLLMClient(api_key="test-key-not-real", timeout_seconds=5, max_retries=0,
                              http_client=httpx2.Client(transport=httpx2.MockTransport(handler)))


def openai_client(answer) -> OpenAILLMClient:
    def handler(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        system, user = body["messages"][0]["content"], json.dumps(body["messages"][1:])
        reply = answer(body, system, user)
        called = isinstance(reply, tuple)
        message = ({"role": "assistant", "content": None, "tool_calls": [{"id": "call_1", "type": "function", "function": {
                       "name": reply[0], "arguments": json.dumps(reply[1])}}]} if called else
                   {"role": "assistant", "content": json.dumps(reply)})
        return httpx2.Response(200, json={
            "id": "chatcmpl-1", "object": "chat.completion", "created": 1, "model": body["model"],
            "choices": [{"index": 0, "finish_reason": "tool_calls" if called else "stop", "message": message}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100}})

    return OpenAILLMClient(api_key="test-key-not-real", base_url="https://example.invalid/openai/v1/",
                           timeout_seconds=5, max_retries=0, http_client=httpx2.Client(transport=httpx2.MockTransport(handler)))


PROVIDERS = {"anthropic": anthropic_client, "openai": openai_client}


@pytest.mark.parametrize("provider", PROVIDERS)
def test_the_coverage_workflow_runs_unchanged_on_both_providers(provider, db_client, db_session, lantern, monkeypatch,
                                                                 test_settings):
    seed(db_session, test_settings)
    client = PROVIDERS[provider](lambda body, system, user: coverage_answer(system, user))
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: client)
    run_id = db_client.post("/api/workflows/article-coverage/runs", json={"input": {"article_id": lantern.id}}).json()["id"]

    run_worker_once(monkeypatch, test_settings)

    run = db_client.get(f"/api/workflow-runs/{run_id}").json()
    assert (run["status"], run["error"]) == ("succeeded", None)
    report = next(step for step in run["steps"] if step["step_id"] == "report")["output"]
    assert report["counts"] == {"covered": 1, "partially_covered": 1, "not_covered": 1, "not_assessed": 0}
    drafted = db_session.scalars(select(DetectionRule).where(DetectionRule.workflow_run_id == run_id)).all()
    assert [rule.status for rule in drafted] == ["pending_review"] * 2


@pytest.mark.parametrize("provider", PROVIDERS)
def test_an_agent_step_runs_on_both_providers(provider, db_client, db_session, lantern, monkeypatch, test_settings):
    db_client.put("/api/skills/title-finder", json=AGENT)
    db_client.put("/api/workflows/titles", json={"name": "Titles", "inputs": [{"name": "article_id", "type": "integer"}],
                                                 "steps": [{"id": "find", "type": "agent", "skill": "title-finder",
                                                            "input": {"article_id": "$input.article_id"}}]})
    client = PROVIDERS[provider](lambda body, system, user: agent_reply(body, lantern.id))
    monkeypatch.setattr(worker, "build_llm_client", lambda settings: client)
    run_id = db_client.post("/api/workflows/titles/runs", json={"input": {"article_id": lantern.id}}).json()["id"]

    run_worker_once(monkeypatch, test_settings)

    (step,) = db_client.get(f"/api/workflow-runs/{run_id}").json()["steps"]
    assert (step["status"], step["output"]) == ("succeeded", {"summary": "Lantern Moth"})
    assert step["trace"]["calls"][0]["status"] == "ok"
    assert step["trace"]["calls"][0]["output"]["title"] == "Lantern Moth"
    assert step["tokens_used"] == 2200
