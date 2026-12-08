"""Agent steps: a skill that calls tools, run as a loop of model turns (slice 6)."""

import pytest

from workflow_engine.definitions import SkillDefinition
from workflow_engine.tests.tools import AGENT_SKILL, BEHAVIOURS_SKILL, make_registry, workflow
from workflow_engine.validation import Caps, Invalid, validate_skill, validate_workflow


def skill_errors(document: dict, caps: Caps = Caps(), registry=None) -> list[str]:
    with pytest.raises(Invalid) as raised:
        validate_skill(document, caps, make_registry() if registry is None else registry)
    return raised.value.errors


def test_an_agent_skill_may_call_only_registered_tools_marked_for_agents():
    validate_skill(AGENT_SKILL, Caps(), make_registry())

    assert skill_errors({**AGENT_SKILL, "allowed_tools": ["shout", "counter", "nope", "shout"]}) == [
        "allowed_tools.1: 'counter' is not a tool agents may call; available: count_words, explode, greet, refuse, shout",
        "allowed_tools.2: 'nope' is an unknown tool; available: count_words, explode, greet, refuse, shout",
        "allowed_tools.3: 'shout' is listed twice",
    ]
    with pytest.raises(Invalid) as raised:
        validate_skill(AGENT_SKILL)
    assert raised.value.errors == ["allowed_tools: cannot be checked without the tool registry"]


def test_an_agent_skill_must_bound_its_turns_and_tokens_within_the_platform_caps():
    assert skill_errors({**AGENT_SKILL, "limits": {"max_output_tokens": 300}}) == [
        "limits.max_turns: required for a skill that calls tools",
        "limits.max_step_tokens: required for a skill that calls tools",
    ]
    limits = {"max_output_tokens": 6000, "max_turns": 12, "max_step_tokens": 5000}
    assert skill_errors({**AGENT_SKILL, "limits": limits}, Caps(max_turns=10)) == [
        "limits.max_turns: at most 10 on this platform",
        "limits.max_output_tokens: must not exceed limits.max_step_tokens",
    ]
    assert skill_errors({**AGENT_SKILL, "limits": {**AGENT_SKILL["limits"], "max_turns": 1}}) == [
        "limits.max_turns: Input should be greater than or equal to 2",
    ]
    assert skill_errors({**BEHAVIOURS_SKILL, "limits": {"max_output_tokens": 500, "max_turns": 3}}) == [
        "limits.max_turns: only for skills that call tools (allowed_tools)",
    ]


def test_a_skill_may_list_at_most_sixteen_tools():
    names = [f"tool_{index}" for index in range(17)]

    assert len(SkillDefinition.model_validate({**AGENT_SKILL, "allowed_tools": names[:16]}).allowed_tools) == 16
    with pytest.raises(ValueError, match="at most 16 items"):
        SkillDefinition.model_validate({**AGENT_SKILL, "allowed_tools": names})


def test_skills_saved_before_agents_keep_their_stored_form():
    # New limit fields are optional, so an unchanged skill is never saved as a new version.
    assert SkillDefinition.model_validate(BEHAVIOURS_SKILL).document()["limits"] == {"max_output_tokens": 500}


def lookup(*skills: dict):
    parsed = {skill["slug"]: SkillDefinition.model_validate(skill) for skill in skills}
    return parsed.get


def test_an_agent_step_runs_a_skill_with_tools_and_a_skill_step_one_without():
    registry = make_registry()
    skills = lookup(AGENT_SKILL, BEHAVIOURS_SKILL)
    validate_workflow(workflow(
        {"id": "greet", "type": "agent", "skill": "loud-greeter", "input": {"who": "$input.who"}},
        {"id": "again", "type": "tool", "tool": "greet", "input": {"name": "$steps.greet.output.greeting"}},
    ), registry, skills=skills)

    with pytest.raises(Invalid) as raised:
        validate_workflow(workflow(
            {"id": "a", "type": "skill", "skill": "loud-greeter", "input": {"who": "$input.who"}},
            {"id": "b", "type": "agent", "skill": "find-behaviours", "input": {"text": "$input.who"}},
            {"id": "c", "type": "agent", "skill": "loud-greeter", "input": {"who": "$input.who", "extra": 1}},
        ), registry, skills=skills)
    assert raised.value.errors == [
        "steps.0.skill: skill 'loud-greeter' calls tools; use an agent step",
        "steps.1.skill: skill 'find-behaviours' calls no tools; use a skill step",
        "steps.2.input.extra: skill 'loud-greeter' has no input 'extra'",
    ]


def test_an_agent_step_can_run_per_item_and_is_refused_when_a_tool_it_needs_is_gone():
    document = workflow(
        {"id": "names", "type": "tool", "tool": "counter"},
        {"id": "each", "type": "for_each", "items": "$steps.names.output.labels", "steps": [
            {"id": "greet", "type": "agent", "skill": "loud-greeter", "input": {"who": "$item"}},
        ]},
    )
    validate_workflow(document, make_registry(), skills=lookup(AGENT_SKILL))

    stale = {**AGENT_SKILL, "allowed_tools": ["shout", "gone"]}  # saved when 'gone' still existed
    with pytest.raises(Invalid) as raised:
        validate_workflow(document, make_registry(), skills=lookup(stale))
    assert raised.value.errors == [
        "steps.1.steps.0.skill: in skill 'loud-greeter', allowed_tools.1: 'gone' is an unknown tool; available: "
        "count_words, explode, greet, refuse, shout",
    ]


# --- The loop, end to end on every database in conftest.py -----------------------------------------------------

from datetime import UTC, datetime  # noqa: E402

from sqlalchemy import update  # noqa: E402

from workflow_engine.ports import ModelError  # noqa: E402
from workflow_engine.runner import claim_and_run_next  # noqa: E402
from workflow_engine.store import (  # noqa: E402
    Run, latest_skill, queue_rerun, queue_run, save_skill, save_workflow, step_results,
)
from workflow_engine.tests.tools import FakeModel, calls  # noqa: E402
from workflow_engine.validation import validate_run_input  # noqa: E402

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
GREET = {"id": "greet", "type": "agent", "skill": "loud-greeter", "input": {"who": "$input.who"}}


def queue(session_factory, *steps: dict, skill: dict = AGENT_SKILL, budget: int = 10_000, who: str = "ann") -> int:
    tools = make_registry()
    with session_factory() as session:
        save_skill(session, validate_skill(skill, Caps(), tools), "tester", NOW)
        definition = validate_workflow(workflow(*(steps or (GREET,)), token_budget=budget), tools,
                                       skills=lambda slug: latest_skill(session, slug))
        version, _ = save_workflow(session, definition, "tester", NOW)
        return queue_run(session, version, validate_run_input(definition, {"who": who}), started_by="tester",
                         token_budget=budget, now=NOW).id


def run(session_factory, model, log=None, fail=None):
    return claim_and_run_next(session_factory, make_registry(log, fail), runner_id="r", model=model, clock=lambda: NOW)


def load(session_factory, run_id):
    with session_factory() as session:
        return session.get(Run, run_id), {(s.step_id, s.item_key): s for s in step_results(session, run_id)}


def test_an_agent_cannot_call_a_tool_outside_its_list_and_answers_after_using_its_tools(session_factory):
    log: list[str] = []
    model = FakeModel(calls(("spend", {"tokens": 99999})), calls(("shout", {"name": "a<b"})), {"greeting": "HI A<B"})
    run_id = queue(session_factory, who="a<b")

    run(session_factory, model, log)

    result, steps = load(session_factory, run_id)
    step = steps[("greet", "")]
    assert (result.status, step.status, step.output, step.model) == ("succeeded", "succeeded", {"greeting": "HI A<B"},
                                                                     "fake-strong")
    assert log == ["shout:a<b"]  # 'spend' was never run
    assert step.trace == {"turns": 3, "stop": "answered", "calls": [
        {"turn": 1, "tool": "spend", "input": {"tokens": 99999}, "status": "refused",
         "error": "Tool 'spend' is not available to this step; available: shout, greet."},
        {"turn": 2, "tool": "shout", "input": {"name": "a<b"}, "status": "ok", "output": {"text": "A<B"}},
    ]}
    # 3 turns of 150 tokens, and the 10 the shout tool records
    assert (step.tokens_used, result.tokens_used) == (460, 460)
    first, second, third = model.calls
    assert first["system"].startswith("You are one step of an automated detection-engineering workflow, working with")
    assert "at most 4 replies" in first["system"] and first["system"].endswith(AGENT_SKILL["instructions"])
    assert first["user"] == '<input>\n{\n "who": "a&lt;b"\n}\n</input>'
    assert (first["tools"], first["final"]) == (["shout", "greet"], False)
    refused, shouted = third["history"][1][0], third["history"][3][0]
    assert refused.is_error and shouted.content == '<tool_result>\n{"text": "A&lt;B"}\n</tool_result>'


def test_bad_arguments_and_tool_errors_go_back_to_the_model_but_a_tool_bug_fails_the_step(session_factory):
    model = FakeModel(calls(("shout", {"nom": "x"})), calls(("refuse", {})), {"greeting": "hi"})
    run_id = queue(session_factory, skill={**AGENT_SKILL, "allowed_tools": ["shout", "refuse", "explode"]})
    run(session_factory, model)
    _, steps = load(session_factory, run_id)
    assert [(c["status"], c["error"]) for c in steps[("greet", "")].trace["calls"]] == [
        ("invalid_input", "Invalid arguments: name: Field required"),
        ("error", "Article 7 not found."),
    ]

    run_id = queue(session_factory, skill={**AGENT_SKILL, "allowed_tools": ["shout", "refuse", "explode"]})
    run(session_factory, FakeModel(calls(("explode", {}))))
    result, steps = load(session_factory, run_id)
    assert (result.status, steps[("greet", "")].error) == ("failed", "internal error in tool 'explode' (RuntimeError)")
    assert steps[("greet", "")].trace["calls"][0]["status"] == "error"


def test_the_last_turn_offers_no_tools_and_the_step_fails_without_an_answer(session_factory):
    model = FakeModel(*[calls(("greet", {"name": "ann"}))] * 4)
    run_id = queue(session_factory)

    run(session_factory, model)

    result, steps = load(session_factory, run_id)
    step = steps[("greet", "")]
    assert (result.status, step.status, step.error) == ("failed", "failed", "no answer within 4 turns")
    assert (step.trace["turns"], step.trace["stop"], len(step.trace["calls"])) == (4, "turn_limit", 3)
    assert [(call["tools"], call["final"]) for call in model.calls] == [(["shout", "greet"], False)] * 3 + [(["shout", "greet"], True)]


def test_an_agent_stops_at_its_step_token_limit_and_the_run_at_its_budget(session_factory):
    limited = {**AGENT_SKILL, "limits": {"max_output_tokens": 300, "max_turns": 4, "max_step_tokens": 300}}
    model = FakeModel(calls(("shout", {"name": "a"})), calls(("shout", {"name": "b"})))
    run_id = queue(session_factory, skill=limited)
    run(session_factory, model)
    result, steps = load(session_factory, run_id)
    assert steps[("greet", "")].error == "token limit (300) reached after 2 turns without an answer"
    assert model.calls[1]["max_tokens"] == 140  # what was left of the step's 300 after 160
    assert steps[("greet", "")].trace["stop"] == "token_limit"

    model = FakeModel(calls(("shout", {"name": "a"})), calls(("shout", {"name": "b"})))
    run_id = queue(session_factory, budget=250)
    run(session_factory, model)
    result, steps = load(session_factory, run_id)
    assert (result.status, result.error) == ("failed", "Token budget spent during step 'greet' after 2 turns.")
    assert (steps[("greet", "")].status, steps[("greet", "")].trace["stop"]) == ("failed", "budget")
    assert model.calls[1]["max_tokens"] == 90


def test_a_model_error_fails_the_step_and_counts_its_tokens(session_factory):
    model = FakeModel(calls(("greet", {"name": "a"})), ModelError("The model declined.", input_tokens=7, output_tokens=3))
    run_id = queue(session_factory)
    run(session_factory, model)
    result, steps = load(session_factory, run_id)
    assert (steps[("greet", "")].error, steps[("greet", "")].tokens_used) == ("The model declined.", 160)


def test_a_cancel_stops_an_agent_between_turns_and_each_turn_records_progress(session_factory):
    run_id = queue(session_factory)
    beats: list = []

    class CancelAfterFirstTurn(FakeModel):
        def call_tools(self, **kwargs):
            with session_factory() as session:
                beats.append(session.get(Run, run_id).heartbeat_at)
                session.execute(update(Run).where(Run.id == run_id).values(cancel_requested=True))
                session.commit()
            return super().call_tools(**kwargs)

    run(session_factory, CancelAfterFirstTurn(calls(("greet", {"name": "a"}))))

    result, steps = load(session_factory, run_id)
    assert (result.status, result.error) == ("cancelled", "Cancelled during step 'greet'.")
    assert (steps[("greet", "")].status, steps[("greet", "")].trace["stop"]) == ("failed", "cancelled")
    assert beats[0] is not None


def test_an_agent_runs_per_item_with_its_trace_in_the_loop_output_and_a_rerun_reuses_it(session_factory):
    each = {"id": "each", "type": "for_each", "items": "$steps.names.output.labels", "steps": [
        {"id": "greet", "type": "agent", "skill": "loud-greeter", "input": {"who": "$item"}},
        {"id": "loud", "type": "tool", "tool": "shout", "input": {"name": "$steps.greet.output.greeting"}},
    ]}
    run_id = queue(session_factory, {"id": "names", "type": "tool", "tool": "counter"}, each)
    run(session_factory, FakeModel({"greeting": "hi a"}, {"greeting": "hi b"}), fail={"hi b"})

    result, steps = load(session_factory, run_id)
    items = steps[("each", "")].output["items"]
    assert result.status == "partially_succeeded"
    assert [item["traces"]["greet"]["turns"] for item in items] == [1, 1]
    assert steps[("greet", "1")].trace == {"turns": 1, "stop": "answered", "calls": []}

    with session_factory() as session:
        rerun = queue_rerun(session, run_id, started_by="tester", token_budget=10_000, now=NOW).id
    model = FakeModel()
    run(session_factory, model)  # nothing fails now; both agent answers are reused, the model is not called
    result, steps = load(session_factory, rerun)
    assert (result.status, model.calls) == ("succeeded", [])
    assert steps[("greet", "1")].trace == {"turns": 1, "stop": "answered", "calls": []}


def test_a_host_whose_model_client_cannot_call_tools_fails_only_agent_steps(session_factory):
    class JsonOnly:
        def complete_json(self, **kwargs):
            raise AssertionError("not called")

    run_id = queue(session_factory)
    run(session_factory, JsonOnly())
    _, steps = load(session_factory, run_id)
    assert steps[("greet", "")].error == "this runner's model client does not support tool calling"


def test_an_agent_and_the_assistant_find_a_tool_served_only_through_get_and_iteration(session_factory):
    """The agent-step half of test_runner's served-tool test: the skill's allowed_tools are checked, the agent calls
    the tool, and the assistant's list_tools lists it, all through `get` and iteration (PORTING.md, step 3)."""
    from workflow_engine.assistant_tools import AssistantContext, ListToolsInput, list_tools
    from workflow_engine.tests.tools import make_serving_registry

    log: list[str] = []
    registry = make_serving_registry(log)
    skill = {**AGENT_SKILL, "allowed_tools": ["served_count"]}
    with session_factory() as session:
        save_skill(session, validate_skill(skill, Caps(), registry), "tester", NOW)
        definition = validate_workflow(workflow(GREET), registry, skills=lambda slug: latest_skill(session, slug))
        version, _ = save_workflow(session, definition, "tester", NOW)
        run_id = queue_run(session, version, validate_run_input(definition, {"who": "ann"}), started_by="tester",
                           token_budget=10_000, now=NOW).id
    model = FakeModel(calls(("served_count", {"text": "a b c"})), {"greeting": "HI"})

    claim_and_run_next(session_factory, registry, runner_id="r", model=model, clock=lambda: NOW)

    result, steps = load(session_factory, run_id)
    assert (result.status, log, model.calls[0]["tools"]) == ("succeeded", ["served_count"], ["served_count"])
    assert steps[("greet", "")].trace["calls"][0]["output"] == {"words": 3}
    context = AssistantContext(session_factory=session_factory, registry=registry, caps=Caps(), author="tester")
    assert "served_count" in [tool.name for tool in list_tools(context, ListToolsInput()).tools]
    assert list_tools(context, ListToolsInput(names=["served_count"])).tools[0].output_schema["required"] == ["words"]
