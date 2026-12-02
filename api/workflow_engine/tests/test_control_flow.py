"""for_each, when, partial success and re-running from failed steps, on every database in conftest.py."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import update

from workflow_engine.runner import claim_and_run_next
from workflow_engine.store import NotRerunnable, Run, queue_rerun, request_cancel, step_results
from workflow_engine.tests.test_runner import load, queue
from workflow_engine.tests.tools import make_registry, workflow
from workflow_engine.validation import Caps, Invalid, validate_workflow

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
NAMES = [{"name": "names", "type": "array"}]


def shout_each(*after: dict, sub: list[dict] | None = None, **loop) -> dict:
    steps = sub or [
        {"id": "loud", "type": "tool", "tool": "shout", "input": {"name": "$item.name"}},
        {"id": "words", "type": "tool", "tool": "count_words", "input": {"text": "$steps.loud.output.text"}},
    ]
    return workflow({"id": "each", "type": "for_each", "items": "$input.names", "steps": steps, **loop}, *after,
                    inputs=NAMES)


def people(*names: str) -> dict:
    return {"names": [{"name": name} for name in names]}


def run_next(session_factory, registry):
    return claim_and_run_next(session_factory, registry, runner_id="runner-1", clock=lambda: NOW)


def rows(steps):
    return [(s.step_id, s.item_key, s.status) for s in steps]


def test_for_each_runs_its_steps_per_item_and_collects_their_outputs(session_factory):
    calls = []
    registry = make_registry(calls)
    run_id = queue(session_factory, shout_each(), people("ada", "bo"), registry)

    run_next(session_factory, registry)

    run, steps = load(session_factory, run_id)
    assert run.status == "succeeded"
    assert calls == ["shout:ada", "count_words", "shout:bo", "count_words"]
    assert rows(steps) == [("each", "", "succeeded"), ("loud", "0", "succeeded"), ("words", "0", "succeeded"),
                           ("loud", "1", "succeeded"), ("words", "1", "succeeded")]
    assert steps[0].output == {"succeeded": 2, "failed": 0, "items": [
        {"index": 0, "item": {"name": "ada"}, "status": "succeeded", "error": None,
         "outputs": {"loud": {"text": "ADA"}, "words": {"words": 1}}},
        {"index": 1, "item": {"name": "bo"}, "status": "succeeded", "error": None,
         "outputs": {"loud": {"text": "BO"}, "words": {"words": 1}}},
    ]}
    assert run.tokens_used == 20


def test_a_failed_item_is_recorded_the_rest_carry_on_and_the_run_partially_succeeds(session_factory):
    calls = []
    registry = make_registry(calls, fail={"bo"})
    after = {"id": "after", "type": "tool", "tool": "greet", "input": {"name": "$$done"}}
    run_id = queue(session_factory, shout_each(after), people("ada", "bo", "cy"), registry)

    run_next(session_factory, registry)

    run, steps = load(session_factory, run_id)
    assert (run.status, run.error) == ("partially_succeeded", None)
    assert calls == ["shout:ada", "count_words", "shout:bo", "shout:cy", "count_words", "greet:$done"]
    assert ("loud", "1", "failed") in rows(steps) and ("words", "1", "succeeded") not in rows(steps)
    each = steps[0]
    assert (each.status, each.output["succeeded"], each.output["failed"]) == ("partially_succeeded", 2, 1)
    assert each.output["items"][1] == {"index": 1, "item": {"name": "bo"}, "status": "failed",
                                       "error": "Step 'loud' failed: cannot shout bo", "outputs": {}}
    assert rows(steps)[-1] == ("after", "", "succeeded")


def test_when_skips_a_step_whose_condition_does_not_hold(session_factory):
    calls = []
    registry = make_registry(calls)
    sub = [
        {"id": "loud", "type": "tool", "tool": "shout", "input": {"name": "$item.name"}},
        {"id": "hello", "type": "tool", "tool": "greet", "input": {"name": "$item.name"},
         "when": {"value": "$item.vip", "in": [True]}},
    ]
    run_id = queue(session_factory, shout_each(sub=sub),
                   {"names": [{"name": "ada", "vip": True}, {"name": "bo", "vip": 1}, {"name": "cy"}]}, registry)

    run_next(session_factory, registry)

    run, steps = load(session_factory, run_id)
    assert run.status == "succeeded"
    assert calls == ["shout:ada", "greet:ada", "shout:bo", "shout:cy"]  # 1 is not true, and a missing field is null
    assert [(s.item_key, s.status, s.output) for s in steps if s.step_id == "hello"] == [
        ("0", "succeeded", {"text": "hello ada"}), ("1", "skipped", None), ("2", "skipped", None)]
    assert steps[0].output["items"][1]["outputs"] == {"loud": {"text": "BO"}, "hello": None}


def test_not_in_runs_the_step_unless_the_value_matches(session_factory):
    calls = []
    registry = make_registry(calls)
    document = workflow(
        {"id": "loud", "type": "tool", "tool": "shout", "input": {"name": "$input.who"}},
        {"id": "hello", "type": "tool", "tool": "greet", "input": {"name": "$input.who"},
         "when": {"value": "$steps.loud.output.text", "not_in": ["ADA"]}},
    )
    first = queue(session_factory, document, {"who": "ada"}, registry)
    second = queue(session_factory, document, {"who": "bo"}, registry)

    run_next(session_factory, registry)
    run_next(session_factory, registry)

    assert [s.status for s in load(session_factory, first)[1]] == ["succeeded", "skipped"]
    assert [s.status for s in load(session_factory, second)[1]] == ["succeeded", "succeeded"]


def test_a_rerun_reuses_what_succeeded_and_runs_the_failed_items_and_what_follows_again(session_factory):
    calls, fail = [], {"bo"}
    registry = make_registry(calls, fail=fail)
    after = {"id": "after", "type": "tool", "tool": "greet", "input": {"name": "$$done"}}
    first = queue(session_factory, shout_each(after), people("ada", "bo"), registry)
    run_next(session_factory, registry)
    calls.clear()
    fail.clear()

    with session_factory() as session:
        second = queue_rerun(session, first, started_by="tester", token_budget=500, now=NOW).id
    run_next(session_factory, registry)

    run, steps = load(session_factory, second)
    assert (run.status, run.rerun_of, run.token_budget) == ("succeeded", first, 500)
    assert calls == ["shout:bo", "count_words", "greet:$done"]  # ada's item was reused
    reused = {(s.step_id, s.item_key) for s in steps if s.reused_from == first}
    assert reused == {("loud", "0"), ("words", "0")}
    assert steps[0].output["succeeded"] == 2
    assert run.tokens_used == 10  # only bo's shout; reused steps spent nothing here


def test_a_rerun_of_a_rerun_reuses_what_either_earlier_run_finished(session_factory):
    calls, fail = [], {"bo", "cy"}
    registry = make_registry(calls, fail=fail)
    first = queue(session_factory, shout_each(), people("ada", "bo", "cy"), registry)
    run_next(session_factory, registry)
    fail.discard("bo")
    with session_factory() as session:
        second = queue_rerun(session, first, started_by="tester", token_budget=500, now=NOW).id
    run_next(session_factory, registry)
    assert load(session_factory, second)[0].status == "partially_succeeded"  # cy still fails
    calls.clear()
    fail.clear()

    with session_factory() as session:
        third = queue_rerun(session, second, started_by="tester", token_budget=500, now=NOW).id
    run_next(session_factory, registry)

    run, steps = load(session_factory, third)
    assert run.status == "succeeded"
    assert calls == ["shout:cy", "count_words"]
    assert {(s.step_id, s.item_key) for s in steps if s.reused_from == second} == {
        ("loud", "0"), ("words", "0"), ("loud", "1"), ("words", "1")}


def test_a_rerun_after_a_failed_step_reuses_the_steps_before_it_only(session_factory):
    calls, fail = [], {"ada"}
    registry = make_registry(calls, fail=fail)
    document = workflow(
        {"id": "hello", "type": "tool", "tool": "greet", "input": {"name": "$input.who"}},
        {"id": "loud", "type": "tool", "tool": "shout", "input": {"name": "$input.who"}},
        {"id": "words", "type": "tool", "tool": "count_words", "input": {"text": "$steps.loud.output.text"}},
    )
    first = queue(session_factory, document, {"who": "ada"}, registry)
    run_next(session_factory, registry)
    assert load(session_factory, first)[0].error == "Step 'loud' failed: cannot shout ada"
    calls.clear()
    fail.clear()

    with session_factory() as session:
        second = queue_rerun(session, first, started_by="tester", token_budget=500, now=NOW).id
    run_next(session_factory, registry)

    run, steps = load(session_factory, second)
    assert run.status == "succeeded"
    assert calls == ["shout:ada", "count_words"]
    assert [(s.step_id, s.reused_from) for s in steps] == [("hello", first), ("loud", None), ("words", None)]


def test_only_runs_that_did_not_fully_succeed_can_be_rerun(session_factory):
    registry = make_registry()
    run_id = queue(session_factory, shout_each(), people("ada"), registry)
    with session_factory() as session:
        with pytest.raises(NotRerunnable):
            queue_rerun(session, run_id, started_by="tester", token_budget=500, now=NOW)  # still queued
    run_next(session_factory, registry)
    with session_factory() as session:
        with pytest.raises(NotRerunnable):
            queue_rerun(session, run_id, started_by="tester", token_budget=500, now=NOW)  # succeeded


def test_a_run_is_rerun_once_and_then_its_rerun_is(session_factory):
    registry = make_registry(fail={"bo"})
    first = queue(session_factory, shout_each(), people("ada", "bo"), registry)
    run_next(session_factory, registry)
    with session_factory() as session:
        second = queue_rerun(session, first, started_by="tester", token_budget=500, now=NOW).id
        with pytest.raises(NotRerunnable, match=f"already re-run as run {second}"):
            queue_rerun(session, first, started_by="tester", token_budget=500, now=NOW)


def test_a_list_longer_than_max_items_fails_the_step_before_any_item_runs(session_factory):
    calls = []
    registry = make_registry(calls)
    run_id = queue(session_factory, shout_each(max_items=2), people("ada", "bo", "cy"), registry)

    run_next(session_factory, registry)

    run, steps = load(session_factory, run_id)
    assert (run.status, run.error) == ("failed", "Step 'each' failed: 3 items; this step allows at most 2")
    assert calls == [] and rows(steps) == [("each", "", "failed")]


def test_a_spent_budget_stops_the_run_between_items_and_says_where(session_factory):
    registry = make_registry()
    run_id = queue(session_factory, {**shout_each(), "limits": {"token_budget": 15}}, people("ada", "bo"), registry)

    run_next(session_factory, registry)

    run, steps = load(session_factory, run_id)
    assert (run.status, run.error) == ("failed", "Token budget spent: 20 of 15 tokens used before step 'words'.")
    assert rows(steps)[0] == ("each", "", "failed")  # closed when the run ended


def test_a_cancel_request_stops_the_run_between_items(session_factory):
    registry = make_registry()
    run_id = queue(session_factory, shout_each(), people("ada", "bo"), registry)
    original = registry.get("count_words").run

    def count_then_cancel(given, context):
        with session_factory() as session:
            request_cancel(session, run_id, NOW)
        return original(given, context)

    registry._tools["count_words"] = registry.get("count_words").__class__(
        "count_words", "Counts words.", registry.get("count_words").input_model,
        registry.get("count_words").output_model, count_then_cancel)

    run_next(session_factory, registry)

    run, steps = load(session_factory, run_id)
    assert (run.status, run.error) == ("cancelled", "Cancelled before step 'loud'.")
    assert [s for s in rows(steps) if s[1] == "1"] == []


# Validation


def errors(document, **caps) -> list[str]:
    with pytest.raises(Invalid) as invalid:
        validate_workflow(document, make_registry(), Caps(**caps) if caps else Caps())
    return invalid.value.errors


COUNTER = {"id": "count", "type": "tool", "tool": "counter"}


def test_item_fields_are_typed_from_the_list_they_come_from():
    labels = {"id": "each", "type": "for_each", "items": "$steps.count.output.labels", "steps": [
        {"id": "loud", "type": "tool", "tool": "shout", "input": {"name": "$item"}},
    ]}
    validate_workflow(workflow(COUNTER, labels), make_registry())

    wrong = {**labels, "steps": [{"id": "n", "type": "tool", "tool": "spend", "input": {"tokens": "$item"}}]}
    assert errors(workflow(COUNTER, wrong)) == ["steps.1.steps.0.input.tokens: expected integer, got string"]


def test_for_each_needs_a_list_and_item_only_exists_inside_it():
    assert errors(workflow(COUNTER, {"id": "each", "type": "for_each", "items": "$steps.count.output.count",
                                     "steps": [{"id": "g", "type": "tool", "tool": "greet", "input": {"name": "$item"}}]})) == [
        "steps.1.items: expected a list, got integer"]
    assert errors(workflow({"id": "g", "type": "tool", "tool": "greet", "input": {"name": "$item.name"}})) == [
        "steps.0.input.name: $item is only available inside a for_each"]
    assert errors(workflow({"id": "each", "type": "for_each", "items": "names", "steps": [
        {"id": "g", "type": "tool", "tool": "greet", "input": {"name": "$$x"}}]})) == [
        "steps.0.items: must be a reference to a list, e.g. $steps.<step id>.output.<field>"]


def test_steps_after_a_for_each_reach_its_sub_steps_only_through_its_output():
    after = {"id": "g", "type": "tool", "tool": "count_words", "input": {"text": "$steps.loud.output.text"}}
    assert errors(shout_each(after)) == [
        "steps.1.input.text: 'loud' is inside for_each 'each'; use $steps.each.output.items"]
    via_output = {"id": "n", "type": "tool", "tool": "spend", "input": {"tokens": "$steps.each.output.failed"}}
    validate_workflow(shout_each(via_output), make_registry())
    wrong_type = {"id": "n", "type": "tool", "tool": "greet", "input": {"name": "$steps.each.output.items.0.outputs.words.words"}}
    assert errors(shout_each(wrong_type)) == ["steps.1.input.name: expected string, got integer or null"]


def test_ids_are_unique_across_sub_steps_and_platform_caps_count_them():
    duplicate = shout_each(sub=[{"id": "each", "type": "tool", "tool": "shout", "input": {"name": "$item.name"}}])
    assert errors(duplicate) == ["steps.0.steps.0.id: 'each' is used by an earlier step"]
    assert "steps: at most 2 steps on this platform, counting steps inside for_each" in errors(shout_each(), max_steps=2)
    assert errors(shout_each(max_items=101)) == ["steps.0.max_items: at most 100 on this platform"]


def test_a_for_each_cannot_nest_another():
    nested = shout_each(sub=[{"id": "inner", "type": "for_each", "items": "$item.names", "steps": [
        {"id": "g", "type": "tool", "tool": "greet", "input": {"name": "$item"}}]}])
    assert any(error.startswith("steps.0.steps.0") for error in errors(nested))


def test_conditions_need_a_reference_and_one_operator_and_make_the_output_nullable():
    def step(when):
        return {"id": "hello", "type": "tool", "tool": "greet", "input": {"name": "$input.who"}, "when": when}

    assert errors(workflow(step({"value": "ada", "in": ["ada"]}))) == [
        "steps.0.when.value: must be a reference, e.g. $steps.<step id>.output.<field>"]
    assert errors(workflow(step({"value": "$input.who", "in": ["a"], "not_in": ["b"]}))) == [
        "steps.0.when: give exactly one of 'in' and 'not_in'"]
    assert errors(workflow(step({"value": "$input.nobody", "in": ["a"]}))) == [
        "steps.0.when.value: no workflow input 'nobody'"]
    consumer = {"id": "words", "type": "tool", "tool": "count_words", "input": {"text": "$steps.hello.output.text"}}
    assert errors(workflow(step({"value": "$input.who", "in": ["ada"]}), consumer)) == [
        "steps.1.input.text: expected string, got null or string"]


def test_references_to_workflow_inputs_are_type_checked_too():
    each = {"id": "each", "type": "for_each", "items": "$input.who", "steps": [
        {"id": "g", "type": "tool", "tool": "greet", "input": {"name": "$item"}}]}
    assert errors(workflow(each)) == ["steps.0.items: expected a list, got string"]
    hello = {"id": "hello", "type": "tool", "tool": "greet", "input": {"name": "$input.who"},
             "when": {"value": "$input.who.first", "in": ["ada"]}}
    assert errors(workflow(hello)) == ["steps.0.when.value: input 'who' is string and has no fields"]


def test_a_condition_is_stored_with_the_published_field_names():
    document = workflow({"id": "hello", "type": "tool", "tool": "greet", "input": {"name": "$input.who"},
                         "when": {"value": "$input.who", "in": ["ada", None]}})
    stored = validate_workflow(document, make_registry()).document()
    assert stored["steps"][0]["when"] == {"value": "$input.who", "in": ["ada", None]}


def test_a_document_without_the_new_fields_is_stored_exactly_as_before():
    document = workflow({"id": "greet", "type": "tool", "tool": "greet", "input": {"name": "$input.who"}})
    stored = validate_workflow(document, make_registry()).document()
    assert stored["steps"] == [{"id": "greet", "type": "tool", "tool": "greet", "input": {"name": "$input.who"}}]


def test_a_stalled_rerun_source_is_not_required_to_have_results(session_factory):
    """A run cancelled before it started has no step results; its re-run simply runs everything."""
    calls = []
    registry = make_registry(calls)
    first = queue(session_factory, shout_each(), people("ada"), registry)
    with session_factory() as session:
        request_cancel(session, first, NOW)
        second = queue_rerun(session, first, started_by="tester", token_budget=500, now=NOW).id
    run_next(session_factory, registry)
    assert load(session_factory, second)[0].status == "succeeded"
    assert calls == ["shout:ada", "count_words"]
