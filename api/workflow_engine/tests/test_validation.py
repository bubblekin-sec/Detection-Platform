import random
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from workflow_engine.definitions import SkillDefinition
from workflow_engine.registry import Tool
from workflow_engine.schemas import model_from_schema
from workflow_engine.validation import Caps, Invalid, _misfits, validate_run_input, validate_workflow
from workflow_engine.tests.tools import AGENT_SKILL, Nothing, make_registry, workflow

GREET = {"id": "greet", "type": "tool", "tool": "greet", "input": {"name": "$input.who"}}
COUNT = {"id": "count", "type": "tool", "tool": "count_words", "input": {"text": "$steps.greet.output.text"}}


def errors_for(document, caps=Caps()) -> list[str]:
    with pytest.raises(Invalid) as raised:
        validate_workflow(document, make_registry(), caps)
    return raised.value.errors


def test_a_wired_two_step_workflow_is_valid_and_stored_with_its_defaults():
    definition = validate_workflow(workflow(GREET, COUNT), make_registry())

    document = definition.document()
    assert document["format_version"] == 1
    assert document["trigger"] == {"type": "manual"}
    assert [step["id"] for step in document["steps"]] == ["greet", "count"]


def test_structural_problems_are_reported_per_field():
    document = workflow({"id": "Bad Id", "type": "tool", "tool": "greet"}, token_budget=-1)
    document["colour"] = "blue"

    errors = errors_for(document)

    assert "steps.0.id: String should match pattern '^[a-z][a-z0-9_]{0,62}$'" in errors
    assert "limits.token_budget: Input should be greater than or equal to 1" in errors
    assert "colour: Extra inputs are not permitted" in errors


def test_unknown_tools_and_inputs_and_missing_required_inputs_are_named():
    errors = errors_for(workflow(
        {"id": "a", "type": "tool", "tool": "teleport"},
        {"id": "b", "type": "tool", "tool": "greet", "input": {"nmae": "x"}},
    ))

    assert errors == [
        "steps.0.tool: unknown tool 'teleport'",
        "steps.1.input.name: required by tool 'greet'",
        "steps.1.input.nmae: tool 'greet' has no input 'nmae'",
    ]


def test_references_must_point_backwards_at_real_inputs_steps_and_fields():
    errors = errors_for(workflow(
        {"id": "a", "type": "tool", "tool": "count_words", "input": {"text": "$steps.b.output.text"}},
        {"id": "b", "type": "tool", "tool": "greet", "input": {"name": "$input.whom"}},
        {"id": "c", "type": "tool", "tool": "count_words", "input": {"text": "$steps.b.output.txt"}},
        {"id": "d", "type": "tool", "tool": "greet", "input": {"name": "$stesp.b"}},
    ))

    assert errors == [
        "steps.0.input.text: 'b' is not an earlier step",
        "steps.1.input.name: no workflow input 'whom'",
        "steps.2.input.text: no field 'txt' in the output of step 'b'",
        "steps.3.input.name: '$stesp.b' is not a reference: use $input.<name>, $steps.<step id>.output or (in a for_each) $item, or write $$ for a literal $",
    ]


def test_types_must_fit_where_they_are_known():
    errors = errors_for(workflow(
        {"id": "count", "type": "tool", "tool": "counter"},
        {"id": "a", "type": "tool", "tool": "greet", "input": {"name": "$steps.count.output.count"}},
        {"id": "b", "type": "tool", "tool": "greet", "input": {"name": 5}},
        {"id": "c", "type": "tool", "tool": "greet", "input": {"name": "$steps.count.output.note"}},
        {"id": "d", "type": "tool", "tool": "greet", "input": {"name": "$steps.count.output.labels.0"}},
        {"id": "e", "type": "tool", "tool": "greet", "input": {"name": "$input.maybe"}},
        inputs=[{"name": "maybe", "type": "string", "required": False}],
    ))

    assert errors == [
        "steps.1.input.name: expected string, got integer",
        "steps.2.input.name: expected string, got integer",
        "steps.3.input.name: expected string, got null or string",
        "steps.5.input.name: expected string, got null or string",
    ]


def test_an_integer_fits_a_number_and_a_dollar_literal_is_escaped():
    definition = validate_workflow(
        workflow({"id": "a", "type": "tool", "tool": "greet", "input": {"name": "$$5 off"}}), make_registry()
    )

    assert definition.steps[0].input == {"name": "$$5 off"}


def test_duplicate_ids_and_platform_maximums_are_rejected():
    errors = errors_for(workflow(GREET, GREET, token_budget=5000), Caps(max_token_budget=1000, max_steps=1))

    assert errors == [
        "limits.token_budget: at most 1000 on this platform",
        "steps: at most 1 steps on this platform, counting steps inside for_each",
        "steps.1.id: 'greet' is used by an earlier step",
    ]


def test_a_zero_budget_and_a_name_too_long_for_the_database_are_rejected():
    document = workflow(GREET, token_budget=0)
    document["name"] = "🛡" * 101  # 101 characters, 202 UTF-16 units: too long for NVARCHAR(200)

    errors = errors_for(document)

    assert errors == [
        "name: must be at most 200 characters (characters outside the Basic Multilingual Plane count twice)",
        "limits.token_budget: Input should be greater than or equal to 1",
    ]


def test_a_path_into_an_output_that_can_take_several_shapes_is_left_to_run_time():
    registry = make_registry()

    class A(BaseModel):
        kind: str = "a"

    class B(BaseModel):
        size: int = 0

    class Either(BaseModel):
        value: A | B

    registry.register(Tool("either", "", Nothing, Either, lambda given, context: Either(value=A())))

    definition = validate_workflow(workflow(
        {"id": "pick", "type": "tool", "tool": "either"},
        {"id": "a", "type": "tool", "tool": "greet", "input": {"name": "$steps.pick.output.value.kind"}},
    ), registry)

    assert len(definition.steps) == 2


def test_a_document_that_is_not_an_object_gets_one_clear_error():
    assert errors_for(["not", "a", "workflow"]) == ["Input should be a valid dictionary or instance of WorkflowDefinition"]


def test_run_input_is_checked_against_the_declared_inputs_strictly():
    definition = validate_workflow(workflow(
        GREET,
        inputs=[{"name": "who", "type": "string"}, {"name": "copy", "type": "integer", "required": False}],
    ), make_registry())

    assert validate_run_input(definition, {"who": "ada"}) == {"who": "ada"}
    with pytest.raises(Invalid) as raised:
        validate_run_input(definition, {"copy": "3", "extra": True})
    assert raised.value.errors == [
        "input.who: Field required",
        "input.copy: Input should be a valid integer",
        "input.extra: Extra inputs are not permitted",
    ]


ARTICLE_INPUT = {"name": "article_id", "type": "integer"}


def triggered(trigger, inputs):
    document = workflow(GREET | {"input": {"name": "hello"}}, inputs=inputs)
    document["trigger"] = trigger
    return document


def test_a_new_article_trigger_names_an_integer_input_and_stores_as_written():
    definition = validate_workflow(triggered({"type": "new_article", "input": "article_id"}, [ARTICLE_INPUT]),
                                   make_registry())

    assert definition.document()["trigger"] == {"type": "new_article", "input": "article_id"}


def test_a_new_article_trigger_needs_an_integer_input_and_no_other_required_one():
    assert errors_for(triggered({"type": "new_article", "input": "who"},
                                [{"name": "who", "type": "string"}])) == [
        "trigger.input: 'who' must be an integer input to receive the article id"]
    assert errors_for(triggered({"type": "new_article", "input": "missing"}, [ARTICLE_INPUT])) == [
        "trigger.input: 'missing' is not an input of this workflow"]
    assert errors_for(triggered({"type": "new_article", "input": "article_id"},
                                [ARTICLE_INPUT, {"name": "who", "type": "string"}])) == [
        "inputs.1.required: a workflow started by a new article can only be given the article id; make 'who' optional"]


def test_a_schedule_runs_daily_at_a_utc_time_with_fixed_input_checked_like_a_run():
    document = triggered({"type": "schedule", "daily_at": "06:30", "input": {"who": "ada"}},
                         [{"name": "who", "type": "string"}])
    assert validate_workflow(document, make_registry()).document()["trigger"] == {
        "type": "schedule", "daily_at": "06:30", "input": {"who": "ada"}}

    assert errors_for(triggered({"type": "schedule", "daily_at": "25:00"}, [])) == [
        "trigger.daily_at: '25:00' isn't a time as HH:MM (UTC), e.g. 09:00"]
    assert errors_for(triggered({"type": "schedule", "daily_at": ["09:00", "9:30"]}, [])) == [
        "trigger.daily_at: '9:30' isn't a time as HH:MM (UTC), e.g. 09:00"]
    assert errors_for(triggered({"type": "schedule", "daily_at": "09:00\n"}, [])) == [
        "trigger.daily_at: '09:00\\n' isn't a time as HH:MM (UTC), e.g. 09:00"]
    assert errors_for(triggered({"type": "schedule", "daily_at": 9}, [])) == [
        "trigger.daily_at: give a time as HH:MM (UTC), e.g. 09:00, or a list of them"]
    assert errors_for(triggered({"type": "schedule", "daily_at": "06:00", "input": {"who": 3}},
                                [{"name": "who", "type": "string"}])) == [
        "trigger.input.who: Input should be a valid string"]
    assert errors_for(triggered({"type": "schedule", "daily_at": "06:00"}, [{"name": "who", "type": "string"}])) == [
        "trigger.input.who: Field required"]


def test_a_schedule_takes_days_and_several_times_stored_in_order():
    def stored(trigger):
        return validate_workflow(triggered(trigger, []), make_registry()).document()["trigger"]

    assert stored({"type": "schedule", "daily_at": ["17:00", "09:00"], "days": ["fri", "mon"]}) == {
        "type": "schedule", "daily_at": ["09:00", "17:00"], "days": ["mon", "fri"], "input": {}}
    assert stored({"type": "schedule", "daily_at": ["09:00"]})["daily_at"] == "09:00"  # one time is a string
    assert "days" not in stored({"type": "schedule", "daily_at": "09:00",
                                 "days": ["sun", "sat", "fri", "thu", "wed", "tue", "mon"]})  # every day

    assert errors_for(triggered({"type": "schedule", "daily_at": "09:00", "days": ["monday"]}, [])) == [
        "trigger.days.0: Input should be 'mon', 'tue', 'wed', 'thu', 'fri', 'sat' or 'sun'"]
    assert errors_for(triggered({"type": "schedule", "daily_at": "09:00", "days": ["mon", "mon"]}, [])) == [
        "trigger.days: mon is listed twice"]
    assert errors_for(triggered({"type": "schedule", "daily_at": ["09:00", "09:00"]}, [])) == [
        "trigger.daily_at: 09:00 is listed twice"]
    assert errors_for(triggered({"type": "schedule", "daily_at": []}, [])) == [
        "trigger.daily_at: List should have at least 1 item after validation, not 0"]
    assert errors_for(triggered({"type": "schedule", "daily_at": "09:00", "days": []}, [])) == [
        "trigger.days: List should have at least 1 item after validation, not 0"]


def test_a_schedule_may_not_ask_for_more_times_than_the_platform_runs_a_day():
    hourly = triggered({"type": "schedule", "daily_at": [f"{hour:02}:00" for hour in range(24)]}, [])
    assert errors_for(hourly, Caps(max_triggered_runs_per_day=10)) == [
        "trigger.daily_at: 24 times a day is more than the 10 triggered runs a workflow may queue a day on this platform"]
    validate_workflow(hourly, make_registry(), Caps(max_triggered_runs_per_day=24))
    validate_workflow(hourly, make_registry())  # the host didn't say: not checked


def test_every_seeded_workflow_still_stores_its_document_unchanged():
    from pathlib import Path
    import json

    from workflow_engine.definitions import WorkflowDefinition

    seeds = sorted((Path(__file__).parents[2] / "app" / "workflows" / "seed").glob("*.workflow.json"))
    assert seeds
    for path in seeds:
        stored = WorkflowDefinition.model_validate(json.loads(path.read_text(encoding="utf-8"))).document()
        assert stored["trigger"] == {"type": "manual"}
        assert WorkflowDefinition.model_validate(stored).document() == stored


class Indicator(BaseModel):
    type: str
    value: str
    note: str | None = None


class Indicators(BaseModel):
    found: list[Indicator] = []
    extra: dict[str, Any] = {}


LOOP = {"id": "each", "type": "for_each", "items": "$steps.find.output.found", "steps": [
    {"id": "shout", "type": "tool", "tool": "shout", "input": {"name": "$item.value"}}]}


def schema(required=(), **properties) -> dict:
    return {"type": "object", "properties": properties, "required": list(required)}


TEXT = {"type": "string"}
EACH_ITEM = schema(
    ["index", "item", "status"], index={"type": "integer"}, item=schema(["type", "value"], type=TEXT, value=TEXT, note=TEXT),
    status={"type": "string", "enum": ["succeeded", "failed"]}, error=TEXT, outputs=schema(shout=schema(["text"], text=TEXT)))


def reading(entry: dict, value="$steps.each.output.items", steps=(LOOP,)) -> list[str]:
    """Problems with a workflow whose last step gives `value` to a skill that takes a list of `entry`."""
    skills = {"report": {
        "slug": "report", "name": "Report", "instructions": "Report.", "model_tier": "fast",
        "limits": {"max_output_tokens": 100}, "output_schema": schema(["text"], text=TEXT),
        "input_schema": schema(["rows"], rows={"type": "array", "items": entry}),
    }, "loud-greeter": AGENT_SKILL}
    registry = make_registry()
    registry.register(Tool("find", "", Nothing, Indicators, lambda given, context: Indicators()))
    document = workflow({"id": "find", "type": "tool", "tool": "find"}, *steps,
                        {"id": "report", "type": "skill", "skill": "report", "input": {"rows": value}}, inputs=[])
    try:
        validate_workflow(document, registry, skills=lambda slug: SkillDefinition.model_validate(skills[slug]))
    except Invalid as invalid:
        return invalid.errors
    return []


def test_a_loops_results_fit_a_skill_that_declares_their_fields():
    assert reading(EACH_ITEM) == []


def test_a_loops_results_do_not_fit_a_skill_that_leaves_an_object_undeclared():
    entry = EACH_ITEM | {"properties": EACH_ITEM["properties"] | {"outputs": schema(shout={"type": "object"})}}

    assert reading(entry) == [
        "steps.2.input.rows: at [].outputs.shout: skill 'report' doesn't accept 'text' (its schema declares no fields "
        "for this object)"]


def test_every_nested_difference_is_named_where_it_is():
    entry = schema(["type", "value", "source"], type={"type": "integer"}, value=TEXT, source=TEXT)

    assert reading(entry, "$steps.find.output.found", steps=()) == [
        "steps.1.input.rows: at []: skill 'report' doesn't accept 'note' (it takes 'type', 'value', 'source'); "
        "at []: skill 'report' requires 'source'; at [].type: expected integer, got string"]


def test_a_nested_value_that_may_be_null_needs_a_field_that_takes_null():
    entry = schema(["type", "value", "note"], type=TEXT, value=TEXT, note=TEXT)

    assert reading(entry, "$steps.find.output.found", steps=()) == [
        "steps.1.input.rows: at [].note: expected string, got null or string"]


def test_a_written_value_is_checked_to_its_fields():
    entry = schema(["kind"], kind={"type": "string", "enum": ["ip", "domain"]}, size={"type": "number"})

    assert reading(entry, [{"kind": "ip", "size": 3}, {"kind": "domain"}], steps=()) == []
    assert reading(entry, [], steps=()) == []
    assert reading(entry, [{"kind": "ip"}, {"kind": "hash"}, {}], steps=()) == [
        "steps.1.input.rows: at [1].kind: expected one of 'ip', 'domain', got 'hash'; at [2]: skill 'report' requires 'kind'"]


def test_an_agents_traces_are_part_of_a_loops_results_only_when_it_has_an_agent():
    agent = LOOP | {"steps": [{"id": "shout", "type": "agent", "skill": "loud-greeter", "input": {"who": "$item.value"}}]}
    entry = EACH_ITEM | {"properties": EACH_ITEM["properties"] | {"outputs": schema(shout=schema(greeting=TEXT))}}

    [error] = reading(entry, steps=(agent,))

    assert error.startswith("steps.2.input.rows: at []: skill 'report' doesn't accept 'traces' (it takes")


def test_fields_known_only_in_the_run_are_left_to_it():
    registry = make_registry()

    class Holder(BaseModel):
        given: Indicator

    class Choice(BaseModel):
        given: Indicator | Nothing | list[str]

    registry.register(Tool("find", "", Nothing, Indicators, lambda given, context: Indicators()))
    registry.register(Tool("hold", "", Holder, Nothing, lambda given, context: Nothing()))
    registry.register(Tool("choose", "", Choice, Nothing, lambda given, context: Nothing()))

    validate_workflow(workflow(
        {"id": "find", "type": "tool", "tool": "find"},
        {"id": "a", "type": "tool", "tool": "hold", "input": {"given": "$steps.find.output.extra"}},
        {"id": "b", "type": "tool", "tool": "hold", "input": {"given": "$input.anything"}},
        {"id": "c", "type": "tool", "tool": "choose", "input": {"given": {"other": 1}}},  # fits one of the shapes
        inputs=[{"name": "anything", "type": "object"}],
    ), registry)


def test_deep_and_repeatedly_nested_outputs_are_compared_to_the_end():
    note = schema(note=TEXT)
    deep = schema(findings={"type": "array", "items": schema(evidence={"type": "array", "items": note})})
    skills = {"look": {
        "slug": "look", "name": "Look", "instructions": "Look.", "model_tier": "fast", "limits": {"max_output_tokens": 100},
        "input_schema": schema(text=TEXT), "output_schema": deep,
    }}
    skills["sum-up"] = skills["look"] | {"slug": "sum-up", "input_schema": schema(seen=deep)}
    registry = make_registry()
    registry.register(Tool("find", "", Nothing, Indicators, lambda given, context: Indicators()))

    def check():
        validate_workflow(workflow(
            {"id": "find", "type": "tool", "tool": "find"},
            {"id": "first", "type": "for_each", "items": "$steps.find.output.found", "steps": [
                {"id": "look", "type": "skill", "skill": "look", "input": {"text": "$item.value"},
                 "when": {"value": "$item.type", "in": ["ip"]}}]},
            {"id": "second", "type": "for_each", "items": "$steps.first.output.items", "steps": [
                {"id": "sum", "type": "skill", "skill": "sum-up", "input": {"seen": "$item.outputs.look"}}]}, inputs=[],
        ), registry, skills=lambda slug: SkillDefinition.model_validate(skills[slug]))

    check()
    note["properties"] = {"note": {"type": "integer"}}
    skills["look"] = skills["look"] | {"output_schema": schema(findings={"type": "array", "items": schema(
        evidence={"type": "array", "items": schema(note=TEXT)})})}
    with pytest.raises(Invalid, match=r"at findings\[\]\.evidence\[\]\.note: expected integer or null, got null or string"):
        check()


class Node(BaseModel):
    name: str
    children: list["Node"] = []


class Nodes(BaseModel):
    nodes: list[Node] | None = None


class Either(BaseModel):
    found: list[Indicator | Node] = []


def test_models_that_refer_to_themselves_and_outputs_of_several_shapes_are_left_to_the_run():
    registry = make_registry()
    registry.register(Tool("tree", "", Nothing, Nodes, lambda given, context: Nodes()))
    registry.register(Tool("plant", "", Nodes, Nothing, lambda given, context: Nothing()))
    validate_workflow(workflow(
        {"id": "pick", "type": "tool", "tool": "tree", "when": {"value": "$input.who", "in": ["x"]}},
        {"id": "a", "type": "tool", "tool": "plant", "input": {"nodes": "$steps.pick.output.nodes"}},
    ), registry)

    target = model_from_schema(schema(["rows"], rows={"type": "array", "items": schema(
        ["type", "value"], type=TEXT, value=TEXT, note=TEXT)}), "Input").model_json_schema()
    either = Either.model_json_schema()
    assert _misfits(either["properties"]["found"], either, target["properties"]["rows"], target, "it") == []


def random_schema(rng: random.Random, depth: int = 0) -> dict:
    kind = rng.choice(["string", "integer", "number", "boolean"] + (["object", "array"] * 3 if depth < 4 else []))
    if kind == "array":
        return {"type": "array", "items": random_schema(rng, depth + 1)}
    if kind != "object":
        return {"type": kind}
    names = rng.sample("abcd", rng.randint(0, 3))
    return schema([name for name in names if rng.random() < 0.6], **{name: random_schema(rng, depth + 1) for name in names})


def varied(rng: random.Random, node: dict) -> dict:
    """`node` with a few small differences, so that pairs which nearly fit are common."""
    if rng.random() < 0.08:
        return random_schema(rng, 3)
    if node["type"] == "array":
        return {"type": "array", "items": varied(rng, node["items"])}
    if node["type"] != "object":
        return node
    properties = {name: varied(rng, child) for name, child in node["properties"].items() if rng.random() > 0.05}
    return schema([name for name in properties if (name in node["required"]) != (rng.random() < 0.08)], **properties)


def samples(node: dict) -> list:
    """Outputs of `node` that between them show every way it can vary: all fields given, then each optional one null."""
    if node["type"] == "array":
        return [[value] for value in samples(node["items"])]
    if node["type"] != "object":
        return {"string": ["x"], "integer": [1], "number": [1.5], "boolean": [True]}[node["type"]]
    fields = {name: samples(child) + ([] if name in node["required"] else [None]) for name, child in node["properties"].items()}
    full = {name: values[0] for name, values in fields.items()}
    return [full] + [full | {name: value} for name, values in fields.items() for value in values[1:]]


def test_the_check_agrees_with_what_the_run_accepts():
    """Over many pairs of skill schemas: a problem is reported exactly when some output of the first would be refused as
    the second's input."""
    rng = random.Random(20261210)
    outcomes = set()
    for _ in range(1500):
        source = schema(["value"], value=random_schema(rng))
        target = varied(rng, source)
        output, given = model_from_schema(source, "Output"), model_from_schema(target, "Input")
        refused = []
        for value in samples(source):
            stored = output.model_validate(value).model_dump(mode="json", by_alias=True)
            try:
                given.model_validate(stored)
            except ValidationError:
                refused.append(stored)
        left, right = output.model_json_schema(), given.model_json_schema()
        problems = _misfits(left, left, right, right, "it")
        assert bool(problems) == bool(refused), (source, target, problems, refused[:1])
        outcomes.add(bool(problems))
    assert outcomes == {True, False}
