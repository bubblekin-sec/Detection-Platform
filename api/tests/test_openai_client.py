"""OpenAILLMClient against canned Chat Completions responses (no network, no key), and the provider settings."""

import json
from pathlib import Path

import httpx2
import pytest
from openai.lib._pydantic import to_strict_json_schema

from app.config import Settings
from app.llm.client import LLMError, LLMRefusal, LLMTool, LLMToolResult
from app.llm.factory import LLMNotConfigured, build_llm_client
from app.llm.openai_client import OpenAILLMClient
from app.profiles.schema import RelevanceVerdict

VALID = json.dumps({"score": 7, "rationale": "Concrete persistence detail.", "signals": ["schtasks"]})


def completion(content: str | None = VALID, finish_reason: str = "stop", tool_calls=None, refusal=None) -> dict:
    return {
        "id": "chatcmpl-test", "object": "chat.completion", "created": 1, "model": "gpt-detect",
        "choices": [{"index": 0, "finish_reason": finish_reason, "message": {
            "role": "assistant", "content": content, "refusal": refusal, "tool_calls": tool_calls}}],
        "usage": {"prompt_tokens": 900, "completion_tokens": 80, "total_tokens": 980,
                  "prompt_tokens_details": {"cached_tokens": 100}},
    }


def client_returning(status: int, body: dict, seen: list | None = None, reasoning_effort: bool = True) -> OpenAILLMClient:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if seen is not None:
            seen.append({"url": str(request.url), "auth": request.headers.get("authorization"),
                         "body": json.loads(request.content)})
        return httpx2.Response(status, json=body, headers={"x-request-id": "req_123"})

    return OpenAILLMClient(api_key="test-key-not-real", base_url="https://example.invalid/openai/v1/",
                           timeout_seconds=5, max_retries=0, reasoning_effort=reasoning_effort,
                           http_client=httpx2.Client(transport=httpx2.MockTransport(handler)))


def call(client: OpenAILLMClient):
    return client.complete_json(model="gpt-detect", system="sys", user="usr", schema=RelevanceVerdict, effort="low",
                                max_tokens=700)


def test_valid_structured_output_is_parsed_with_usage_from_the_configured_endpoint():
    seen: list = []

    result = call(client_returning(200, completion(), seen))

    assert result.output == RelevanceVerdict(score=7, rationale="Concrete persistence detail.", signals=["schtasks"])
    assert (result.model, result.usage.input_tokens, result.usage.output_tokens, result.usage.cache_read_tokens) == (
        "gpt-detect", 900, 80, 100)
    sent = seen[0]
    assert sent["url"] == "https://example.invalid/openai/v1/chat/completions"
    assert sent["auth"] == "Bearer test-key-not-real"
    body = sent["body"]
    assert body["messages"] == [{"role": "system", "content": "sys"}, {"role": "user", "content": "usr"}]
    assert (body["max_completion_tokens"], body["reasoning_effort"]) == (700, "low")
    assert "max_tokens" not in body
    response_format = body["response_format"]
    assert (response_format["type"], response_format["json_schema"]["strict"]) == ("json_schema", True)
    assert response_format["json_schema"]["schema"]["additionalProperties"] is False


def test_reasoning_effort_can_be_left_out_for_deployments_that_reject_it():
    seen: list = []
    call(client_returning(200, completion(), seen, reasoning_effort=False))
    assert "reasoning_effort" not in seen[0]["body"]


@pytest.mark.parametrize(("body", "kind", "match"), [
    (completion(None, refusal="I can't help with that."), LLMRefusal, "declined"),
    (completion('{"score": 3', finish_reason="content_filter"), LLMRefusal, "content filter"),
    (completion('{"score": 3, "rat', finish_reason="length"), LLMError, "700-token limit"),
    (completion('{"score": "high"}'), LLMError, "does not match"),
])
def test_refused_filtered_cut_off_or_misshapen_replies_are_readable_errors_with_the_tokens_billed(body, kind, match):
    with pytest.raises(kind, match=match) as raised:
        call(client_returning(200, body))
    assert (raised.value.usage.input_tokens, raised.value.usage.output_tokens) == (900, 80)


@pytest.mark.parametrize(("status", "body", "kind", "systemic", "retryable", "match"), [
    (401, {"error": {"message": "bad key"}}, LLMError, True, False, "OPENAI_API_KEY"),
    (404, {"error": {"message": "no deployment"}}, LLMError, True, False, "deployment gpt-detect was not found"),
    (429, {"error": {"message": "slow down"}}, LLMError, True, True, "429"),
    (503, {"error": {"message": "busy"}}, LLMError, True, True, "503: busy"),
    (400, {"error": {"message": "unsupported parameter: reasoning_effort", "code": "unsupported_parameter"}},
     LLMError, True, False, "unsupported parameter"),
    (400, {"error": {"message": "blocked", "code": "content_filter"}}, LLMRefusal, False, False, "content filter"),
    (400, {"error": {"message": "too long", "code": "context_length_exceeded"}}, LLMError, False, False, "too long"),
])
def test_endpoint_errors_are_mapped_without_echoing_the_key(status, body, kind, systemic, retryable, match):
    with pytest.raises(kind, match=match) as raised:
        call(client_returning(status, body))
    assert (raised.value.systemic, raised.value.retryable) == (systemic, retryable)
    assert "test-key-not-real" not in str(raised.value)


TOOLS = [LLMTool(name="catalog_candidates", description="Search the catalog.",
                 input_schema={"type": "object", "properties": {"text": {"type": "string"}}})]


def tool_turn(client, history=(), final=False):
    return client.complete_with_tools(model="gpt-detect", system="sys", user="usr", history=list(history), tools=TOOLS,
                                      schema=RelevanceVerdict, final=final, effort="high", max_tokens=900)


def test_a_tool_call_comes_back_as_a_call_and_the_conversation_is_replayed_in_chat_form():
    seen: list = []
    calls = [{"id": "call_1", "type": "function", "function": {"name": "catalog_candidates",
                                                               "arguments": '{"text": "rundll32"}'}}]
    turn = tool_turn(client_returning(200, completion(None, "tool_calls", calls), seen))

    assert [(c.id, c.name, c.arguments) for c in turn.calls] == [("call_1", "catalog_candidates", {"text": "rundll32"})]
    body = seen[0]["body"]
    assert (body["tool_choice"], body["parallel_tool_calls"]) == ("auto", False)
    assert body["tools"][0] == {"type": "function", "function": {"name": "catalog_candidates",
                                                                 "description": "Search the catalog.",
                                                                 "parameters": TOOLS[0].input_schema}}

    seen.clear()
    answer = tool_turn(client_returning(200, completion(), seen),
                       history=[turn, (LLMToolResult("call_1", "no rules", is_error=True),)], final=True)
    assert answer.answer.score == 7
    messages = seen[0]["body"]["messages"]
    assert messages[2] == {"role": "assistant", "content": None, "tool_calls": calls}
    assert messages[3] == {"role": "tool", "tool_call_id": "call_1", "content": "Error: no rules"}
    assert seen[0]["body"]["tool_choice"] == "none"


def test_arguments_that_are_not_a_json_object_reach_the_engine_as_none():
    calls = [{"id": "call_1", "type": "function", "function": {"name": "catalog_candidates", "arguments": "[1, 2"}}]
    turn = tool_turn(client_returning(200, completion(None, "tool_calls", calls)))
    assert turn.calls[0].arguments is None


def _not_strict(node, path="$") -> list[str]:
    """Where a schema breaks strict mode's rules: every object closed, and every property required."""
    problems = []
    if isinstance(node, dict):
        if node.get("type") == "object" or "properties" in node:
            if node.get("additionalProperties") is not False:
                problems.append(f"{path}: additionalProperties is not false")
            if set(node.get("required", [])) != set(node.get("properties", {})):
                problems.append(f"{path}: not every property is required")
        for key, value in node.items():
            problems += _not_strict(value, f"{path}.{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            problems += _not_strict(value, f"{path}[{index}]")
    return problems


def app_schemas():
    """Every structured output the pipeline and the seeded skills ask a model for."""
    import yaml

    from app.profiles.schema import KqlDraft, ProfileDefinition, SigmaDraft, extraction_schema
    from app.profiles.seed import SEED_DIR, _definition
    from workflow_engine.definitions import SkillDefinition
    from workflow_engine.validation import skill_models

    schemas = [RelevanceVerdict, SigmaDraft, KqlDraft]
    for path in SEED_DIR.iterdir():
        if path.name.endswith(".yaml"):
            definition = _definition(yaml.safe_load(path.read_text(encoding="utf-8"))["definition"])
            schemas.append(extraction_schema(ProfileDefinition.model_validate(definition)))
    seed = Path(__file__).parent.parent / "app" / "workflows" / "seed"
    for path in sorted(seed.glob("*.skill.json")):
        schemas.append(skill_models(SkillDefinition.model_validate(json.loads(path.read_text(encoding="utf-8"))))[1])
    return schemas


@pytest.mark.parametrize("schema", app_schemas(), ids=lambda schema: schema.__name__)
def test_every_structured_output_the_app_asks_for_converts_to_a_strict_schema(schema):
    assert _not_strict(to_strict_json_schema(schema)) == []


def settings(**values) -> Settings:
    return Settings(_env_file=None, **values)


def test_the_openai_provider_needs_its_endpoint_and_key_and_deployment_names():
    with pytest.raises(LLMNotConfigured, match="OPENAI_BASE_URL and OPENAI_API_KEY not set"):
        build_llm_client(settings(llm_provider="openai"))
    with pytest.raises(LLMNotConfigured, match="RELEVANCE_MODEL, EXTRACTION_MODEL, RULES_MODEL, WORKFLOW_FAST_MODEL, "
                                               "WORKFLOW_STRONG_MODEL still name Claude models"):
        build_llm_client(settings(llm_provider="openai", openai_base_url="https://x.invalid/v1/", openai_api_key="k"))
    deployments = {name: "gpt-detect" for name in ("relevance_model", "extraction_model", "rules_model",
                                                    "workflow_fast_model", "workflow_strong_model")}
    client = build_llm_client(settings(llm_provider="openai", openai_base_url="https://x.invalid/v1/",
                                       openai_api_key="k", **deployments))
    assert client.provider == "openai"
