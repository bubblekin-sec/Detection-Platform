"""Every tool says what it is and what it touches (app/workflows/tool_kinds.py), on GET /api/tools."""

import json
from pathlib import Path

from sqlalchemy.orm import sessionmaker

from app.workflows import build_registry
from app.workflows.tool_kinds import ASSISTANT_TOOL_NAMES, CODE_TOOL_ACCESS, tool_access


def test_every_registered_code_tool_has_an_access_word(db_session, test_settings):
    registry = build_registry(sessionmaker(db_session.get_bind()), test_settings)

    undescribed = sorted(name for name in registry.code_tool_names() if tool_access(name, "code") is None)

    assert undescribed == [], f"Say what these tools touch in app/workflows/tool_kinds.py: {undescribed}"
    assert set(CODE_TOOL_ACCESS) <= registry.code_tool_names()  # nothing described that no longer exists


def test_the_assistant_tools_are_the_ones_the_seeded_assistant_may_call():
    seed = Path(__file__).parents[1] / "app" / "workflows" / "seed" / "assistant.skill.json"

    # A new assistant tool listed in the seed but not here would show in the library as a built-in tool.
    assert ASSISTANT_TOOL_NAMES == set(json.loads(seed.read_text(encoding="utf-8"))["allowed_tools"])


def test_the_tools_route_gives_each_tool_its_kind_and_access(db_client):
    tools = {tool["name"]: tool for tool in db_client.get("/api/tools").json()}

    assert {name: (tools[name]["kind"], tools[name]["access"]) for name in
            ("get_article", "defender_alerts", "virustotal_lookup", "draft_sigma_rule", "request_review", "verify_quotes")} == {
        "get_article": ("code", "reads_platform"), "defender_alerts": ("code", "reads_tenant"),
        "virustotal_lookup": ("code", "outside_service"), "draft_sigma_rule": ("code", "writes_draft"),
        "request_review": ("code", "asks_person"), "verify_quotes": ("code", "computes")}
    assert (tools["save_draft"]["assistant"], tools["get_article"]["assistant"]) == (True, False)


def test_one_tool_is_served_with_the_workflows_and_agents_that_use_it(db_client):
    from tests.test_workflow_skills_api import AGENT
    from tests.test_workflows_api import TWO_STEPS

    assert db_client.put("/api/workflows/article-twice", json=TWO_STEPS).status_code == 201
    assert db_client.put("/api/skills/title-finder", json=AGENT).status_code == 201

    tool = db_client.get("/api/tools/get_article").json()

    assert (tool["kind"], tool["access"], tool["for_agents"]) == ("code", "reads_platform", True)
    assert (tool["workflows"], tool["skills"]) == (["article-twice"], ["title-finder"])
    assert db_client.get("/api/tools/no_such_tool").json()["detail"]["errors"] == ["Tool 'no_such_tool' not found."]
