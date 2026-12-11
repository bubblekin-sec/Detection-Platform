"""What a step was given and what its `when` compared, worked out again from what a run stored. Every case goes
through the real runner first, on every database in conftest.py, so the reader is held to what the runner did."""

from datetime import UTC, datetime

import pytest

from workflow_engine.definitions import WorkflowDefinition
from workflow_engine.step_inputs import Decision, step_input
from workflow_engine.store import DefinitionVersion, Run, queue_rerun, step_results
from workflow_engine.tests.test_agent import queue as queue_agent, run as run_agent
from workflow_engine.tests.test_control_flow import people, run_next, shout_each
from workflow_engine.tests.test_runner import queue
from workflow_engine.tests.tools import FakeModel, calls, make_registry, workflow

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
LOUD = {"id": "loud", "type": "tool", "tool": "shout", "input": {"name": "$input.who"}}
WORDS = {"id": "words", "type": "tool", "tool": "count_words", "input": {"text": "$steps.loud.output.text"}}


def given(session_factory, run_id, step_id, item_key=""):
    """`step_input` for a stored run, loaded the way a host's route loads it."""
    with session_factory() as session:
        run = session.get(Run, run_id)
        definition = WorkflowDefinition.model_validate(session.get(DefinitionVersion, run.workflow_version_id).document)
        return step_input(definition, run.input, step_results(session, run_id), step_id, item_key)


def test_a_step_was_given_the_run_input_and_the_outputs_of_the_steps_before_it(session_factory):
    registry = make_registry()
    document = workflow(LOUD, WORDS, {"id": "hello", "type": "tool", "tool": "greet", "input": {"name": "$$done"}})
    run_id = queue(session_factory, document, {"who": "ada"}, registry)
    run_next(session_factory, registry)

    loud, words, hello = (given(session_factory, run_id, step) for step in ("loud", "words", "hello"))

    assert (loud.type, loud.input, loud.when, loud.error) == ("tool", {"name": "ada"}, None, None)
    assert words.input == {"text": "ADA"}
    assert hello.input == {"name": "$done"}  # "$$" is a literal "$", as the tool received it
    assert (loud.in_loop, loud.item) == (False, None)


def test_a_loop_was_given_its_list_and_each_of_its_steps_its_item_and_the_outputs_before_it(session_factory):
    registry = make_registry()
    run_id = queue(session_factory, shout_each(), people("ada", "bo"), registry)
    run_next(session_factory, registry)

    each = given(session_factory, run_id, "each")
    loud, words = given(session_factory, run_id, "loud", "1"), given(session_factory, run_id, "words", "1")

    assert (each.type, each.input) == ("for_each", {"items": [{"name": "ada"}, {"name": "bo"}]})
    assert (loud.in_loop, loud.item, loud.input) == (True, {"name": "bo"}, {"name": "bo"})
    assert words.input == {"text": "BO"}  # this item's own earlier step, not the first item's


def test_a_skipped_step_says_what_its_condition_compared_and_received_no_input(session_factory):
    registry = make_registry()
    sub = [
        {"id": "loud", "type": "tool", "tool": "shout", "input": {"name": "$item.name"}},
        {"id": "hello", "type": "tool", "tool": "greet", "input": {"name": "$item.name"},
         "when": {"value": "$item.vip", "in": [True]}},
    ]
    run_id = queue(session_factory, shout_each(sub=sub),
                   {"names": [{"name": "ada", "vip": True}, {"name": "bo", "vip": 1}, {"name": "cy"}]}, registry)
    run_next(session_factory, registry)

    ada, bo, cy = (given(session_factory, run_id, "hello", key) for key in ("0", "1", "2"))

    assert (ada.when, ada.input) == (Decision("$item.vip", True, True), {"name": "ada"})
    assert (bo.when, bo.input) == (Decision("$item.vip", 1, False), None)  # 1 is not true
    assert (cy.when, cy.input) == (Decision("$item.vip", None, False), None)  # a missing field is null


def test_a_condition_on_an_earlier_step_output_is_compared_with_what_that_step_stored(session_factory):
    registry = make_registry()
    document = workflow(LOUD, {**WORDS, "when": {"value": "$steps.loud.output.text", "not_in": ["ADA"]}})
    first = queue(session_factory, document, {"who": "ada"}, registry)
    second = queue(session_factory, document, {"who": "bo"}, registry)
    run_next(session_factory, registry)
    run_next(session_factory, registry)

    assert given(session_factory, first, "words").when == Decision("$steps.loud.output.text", "ADA", False)
    ran = given(session_factory, second, "words")
    assert (ran.when, ran.input) == (Decision("$steps.loud.output.text", "BO", True), {"text": "BO"})


def test_a_step_reused_by_a_rerun_shows_the_input_it_first_ran_with(session_factory):
    fail = {"bo"}
    registry = make_registry(fail=fail)
    first = queue(session_factory, shout_each(), people("ada", "bo"), registry)
    run_next(session_factory, registry)
    fail.clear()
    with session_factory() as session:
        second = queue_rerun(session, first, started_by="tester", token_budget=500, now=NOW).id
    run_next(session_factory, registry)

    reused, again = given(session_factory, second, "words", "0"), given(session_factory, second, "words", "1")

    assert reused.input == {"text": "ADA"} == given(session_factory, first, "words", "0").input
    assert again.input == {"text": "BO"}


def test_a_failed_item_shows_the_step_that_failed_and_none_after_it(session_factory):
    registry = make_registry(fail={"bo"})
    run_id = queue(session_factory, shout_each(), people("ada", "bo"), registry)
    run_next(session_factory, registry)

    assert given(session_factory, run_id, "loud", "1").input == {"name": "bo"}
    with pytest.raises(LookupError, match="'words' did not start for item 1"):
        given(session_factory, run_id, "words", "1")


def test_a_run_that_stopped_part_way_shows_the_steps_it_reached(session_factory):
    registry = make_registry(fail={"ada"})
    run_id = queue(session_factory, workflow(LOUD, WORDS), {"who": "ada"}, registry)
    run_next(session_factory, registry)

    assert given(session_factory, run_id, "loud").input == {"name": "ada"}
    with pytest.raises(LookupError, match="'words' did not start"):
        given(session_factory, run_id, "words")


def test_a_loop_that_failed_before_its_items_still_shows_what_it_was_given(session_factory):
    registry = make_registry()
    run_id = queue(session_factory, shout_each(max_items=1), people("ada", "bo"), registry)
    run_next(session_factory, registry)

    assert given(session_factory, run_id, "each").input == {"items": [{"name": "ada"}, {"name": "bo"}]}


def test_an_optional_input_that_was_not_given_is_null(session_factory):
    registry = make_registry()
    document = workflow({"id": "hello", "type": "tool", "tool": "greet", "input": {"name": "$input.who"},
                         "when": {"value": "$input.loud", "not_in": [True]}},
                        inputs=[{"name": "who", "type": "string"}, {"name": "loud", "type": "boolean", "required": False}])
    run_id = queue(session_factory, document, {"who": "ada"}, registry)
    run_next(session_factory, registry)

    hello = given(session_factory, run_id, "hello")

    assert (hello.when, hello.input) == (Decision("$input.loud", None, True), {"name": "ada"})


def test_an_agent_step_was_given_its_wired_input(session_factory):
    run_id = queue_agent(session_factory, who="ann")
    run_agent(session_factory, FakeModel(calls(("shout", {"name": "ann"})), {"greeting": "HI ANN"}))

    greet = given(session_factory, run_id, "greet")

    assert (greet.type, greet.input) == ("agent", {"who": "ann"})


def test_a_step_the_workflow_does_not_have_or_a_wrong_item_is_not_found(session_factory):
    registry = make_registry()
    run_id = queue(session_factory, shout_each(), people("ada"), registry)
    run_next(session_factory, registry)

    for step_id, item_key, message in [
        ("nope", "", "no step 'nope'"),
        ("loud", "", "'loud' runs once per item of 'each'"),  # a sub-step needs its item
        ("loud", "7", "'loud' did not start for item 7"),
        ("loud", "x", "'loud' did not start for item x"),
        ("each", "0", "'each' is not inside a for_each"),
    ]:
        with pytest.raises(LookupError, match=message):
            given(session_factory, run_id, step_id, item_key)
