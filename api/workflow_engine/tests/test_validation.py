import pytest
from pydantic import BaseModel

from workflow_engine.registry import Tool
from workflow_engine.validation import Caps, Invalid, validate_run_input, validate_workflow
from workflow_engine.tests.tools import Nothing, make_registry, workflow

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
