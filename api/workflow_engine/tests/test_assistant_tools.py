"""The assistant tool set (slice 7): it reads, checks and drafts definitions and files tool requests, and can never
run, version or register anything."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select

from workflow_engine import assistant_tools
from workflow_engine.assistant_tools import (
    ASSISTANT_TOOLS,
    AssistantContext,
    DocumentInput,
    DraftInput,
    GetDefinitionInput,
    KindInput,
    ListToolsInput,
    ProposeRunInput,
    ToolRequestInput,
    assistant_tool_specs,
    get_definition,
    get_definition_schema,
    list_definitions,
    list_tools,
    propose_run,
    request_tool,
    save_draft,
    register_assistant_tools,
    validate_definition,
)
from workflow_engine.registry import ToolContext, ToolError
from workflow_engine.store import (
    DefinitionVersion, Run, definition_versions, drafts_for_run, get_draft, latest_skill, latest_version, queue_run,
    save_skill, save_workflow,
)
from workflow_engine.tests.tools import BEHAVIOURS_SKILL, make_registry, workflow
from workflow_engine.validation import Caps, validate_skill, validate_workflow

NOW = datetime(2026, 12, 4, tzinfo=UTC)
GREETING = workflow({"id": "hello", "type": "tool", "tool": "greet", "input": {"name": "$input.who"}})


def context(session_factory, registry=None) -> AssistantContext:
    return AssistantContext(session_factory, registry or make_registry(), Caps(), "analyst")


def counts(session_factory) -> tuple[int, int]:
    with session_factory() as session:
        return (session.scalar(select(func.count()).select_from(Run)),
                session.scalar(select(func.count()).select_from(DefinitionVersion)))


def test_the_tool_set_is_read_check_and_draft_only():
    assert [tool.name for tool in ASSISTANT_TOOLS] == [
        "list_tools", "list_definitions", "get_definition", "get_definition_schema", "validate_definition", "save_draft",
        "propose_run", "request_tool"]
    source = Path(assistant_tools.__file__).read_text(encoding="utf-8")
    for forbidden in ("queue_run", "queue_rerun", "queue_checked_run", "new_run", "fire_", "save_definition",
                      "save_workflow", "save_skill", "claim_", "request_cancel"):
        assert forbidden not in source, forbidden
    # Only register_assistant_tools registers anything, and only the tool set itself: a tool request never does.
    assert source.count("registry.tool(") == 1
    assert [spec["name"] for spec in assistant_tool_specs()] == [tool.name for tool in ASSISTANT_TOOLS]
    assert all(spec["input_schema"]["type"] == "object" for spec in assistant_tool_specs())


def test_it_lists_tools_and_saved_definitions_and_reads_any_version(session_factory):
    registry = make_registry()
    with session_factory() as session:
        save_skill(session, validate_skill(BEHAVIOURS_SKILL), "someone", NOW)
        save_workflow(session, validate_workflow(GREETING, registry, Caps()), "someone", NOW)
        save_workflow(session, validate_workflow({**GREETING, "description": "Second."}, registry, Caps()), "someone", NOW)
    before = counts(session_factory)
    ctx = context(session_factory, registry)

    tools = {tool.name: tool for tool in list_tools(ctx, ListToolsInput()).tools}
    assert (tools["greet"].for_agents, tools["spend"].for_agents, tools["greet"].input_schema) == (True, False, None)
    (greet,) = list_tools(ctx, ListToolsInput(names=["greet", "greet"])).tools
    assert greet.input_schema["required"] == ["name"]
    with pytest.raises(ToolError, match="No tool named 'nope'"):
        list_tools(ctx, ListToolsInput(names=["nope"]))
    (greeting,) = list_definitions(ctx, KindInput(kind="workflow")).definitions
    assert (greeting.slug, greeting.latest_version, greeting.description) == ("greeting", 2, "Second.")
    assert [d.slug for d in list_definitions(ctx, KindInput(kind="skill")).definitions] == [BEHAVIOURS_SKILL["slug"]]
    first = get_definition(ctx, GetDefinitionInput(kind="workflow", slug="greeting", version=1))
    assert (first.version, first.document.get("description", "")) == (1, "")
    assert get_definition(ctx, GetDefinitionInput(kind="workflow", slug="greeting")).version == 2
    with pytest.raises(ToolError, match="No workflow 'nope'. list_definitions shows what exists."):
        get_definition(ctx, GetDefinitionInput(kind="workflow", slug="nope"))
    assert get_definition_schema(ctx, KindInput(kind="skill")).json_schema["properties"]["kind"]["const"] == "skill"

    assert counts(session_factory) == before


def test_it_validates_a_document_as_saving_would(session_factory):
    ctx = context(session_factory)
    broken = workflow({"id": "hello", "type": "tool", "tool": "greet", "input": {"name": "$steps.later.output.text"}})

    assert validate_definition(ctx, DocumentInput(kind="workflow", document=GREETING)).valid
    result = validate_definition(ctx, DocumentInput(kind="workflow", document=broken))
    assert (result.valid, result.errors) == (False, ["steps.0.input.name: 'later' is not an earlier step"])
    assert validate_definition(ctx, DocumentInput(kind="skill", document={"slug": "x"})).valid is False
    assert counts(session_factory) == (0, 0)


def test_registered_tools_are_agent_tools_that_work_for_whoever_started_the_run(session_factory):
    registry = make_registry()
    seen = []
    register_assistant_tools(registry, session_factory, Caps(), author_of_run=lambda run_id: seen.append(run_id) or "ana")

    tool = registry.get("validate_definition")
    assert tool.for_agents
    output = tool.run(DocumentInput(kind="workflow", document=GREETING), ToolContext(run_id=7, step_id="assist"))
    assert (output.valid, seen) == (True, [7])


def test_a_valid_document_becomes_a_draft_never_a_version(session_factory):
    ctx = AssistantContext(session_factory, make_registry(), Caps(), "analyst", clock=lambda: NOW)

    saved = save_draft(ctx, DraftInput(kind="workflow", document=GREETING, note="  Greets someone.  "))

    with session_factory() as session:
        draft = get_draft(session, saved.draft_id)
        assert (draft.kind, draft.slug, draft.name, draft.author, draft.note, draft.run_id) == (
            "workflow", "greeting", "Greeting", "analyst", "Greets someone.", None)
        assert draft.document == validate_workflow(GREETING, make_registry(), Caps()).document()
        assert (latest_version(session, "workflow", "greeting"), definition_versions(session, "workflow", "greeting")) == (
            None, [])
    assert counts(session_factory) == (0, 0)
    assert "cannot run until a person" in saved.note


def test_an_invalid_document_is_refused_with_its_problems_and_nothing_is_stored(session_factory):
    broken = workflow({"id": "hello", "type": "tool", "tool": "nope", "input": {}})
    with pytest.raises(ToolError, match="Not saved; fix these and call save_draft again: steps.0.tool: unknown tool 'nope'"):
        save_draft(context(session_factory), DraftInput(kind="workflow", document=broken))
    with session_factory() as session:
        assert get_draft(session, 1) is None


def test_a_draft_saved_by_an_agent_step_records_its_run_and_whoever_started_it(session_factory):
    registry = make_registry()
    register_assistant_tools(registry, session_factory, Caps())
    with session_factory() as session:
        version, _ = save_workflow(session, validate_workflow(GREETING, registry, Caps()), "someone", NOW)
        run = queue_run(session, version, {"who": "x"}, started_by="ana", token_budget=100, now=NOW)

    output = registry.get("save_draft").run(DraftInput(kind="workflow", document={**GREETING, "slug": "greeting-2"}),
                                            ToolContext(run_id=run.id, step_id="assist"))

    with session_factory() as session:
        (draft,) = drafts_for_run(session, run.id)
        assert (draft.id, draft.author, draft.slug, draft.base_version) == (output.draft_id, "ana", "greeting-2", None)


def test_a_draft_of_a_saved_definition_records_the_version_it_would_replace(session_factory):
    registry = make_registry()
    with session_factory() as session:
        save_workflow(session, validate_workflow(GREETING, registry, Caps()), "someone", NOW)
    saved = save_draft(context(session_factory, registry),
                       DraftInput(kind="workflow", document={**GREETING, "description": "Friendlier."}))
    with session_factory() as session:
        save_workflow(session, validate_workflow({**GREETING, "description": "Meanwhile."}, registry, Caps()), "b", NOW)
        draft = get_draft(session, saved.draft_id)
        assert (draft.base_version, latest_version(session, "workflow", "greeting").version) == (1, 2)


def test_a_note_must_fit_its_column_on_sql_server_too():
    with pytest.raises(ValueError, match="at most 500 characters"):
        DraftInput(kind="workflow", document=GREETING, note="😀" * 300)


LOOKUP = {
    "name": "domain_reputation",
    "purpose": "Looks one domain up in the reputation service and returns its verdict.",
    "input_schema": {"type": "object", "required": ["domain"], "properties": {"domain": {"type": "string", "maxLength": 253}}},
    "output_schema": {"type": "object", "required": ["verdict"], "properties": {
        "verdict": {"type": "string", "enum": ["malicious", "suspicious", "clean", "unknown"]}}},
    "example": {"input": {"domain": "example.test"}, "output": {"verdict": "clean"}},
    "considered": [{"tool": "greet", "why_not": "It greets a name; it looks nothing up."}],
    "reaches": "The reputation service's HTTPS API, with an API key.",
    "writes": False,
    "note": "Needed by a workflow that checks an article's domains.",
}


def test_a_tool_request_is_stored_as_a_spec_for_a_developer_and_nothing_becomes_callable(session_factory):
    registry = make_registry()
    ctx = AssistantContext(session_factory, registry, Caps(), "analyst", clock=lambda: NOW)

    asked = request_tool(ctx, ToolRequestInput(**LOOKUP))

    with session_factory() as session:
        draft = get_draft(session, asked.draft_id)
        assert (draft.kind, draft.slug, draft.name, draft.author, draft.note, draft.base_version, draft.run_id) == (
            "tool_request", "domain_reputation", "domain_reputation", "analyst",
            "Needed by a workflow that checks an article's domains.", None, None)
        assert draft.document == {"kind": "tool_request", **{key: value for key, value in LOOKUP.items() if key != "note"}}
    assert registry.get("domain_reputation") is None
    assert counts(session_factory) == (0, 0)
    assert "developer" in asked.note
    # A workflow that uses the requested tool is still refused: a request registers nothing.
    uses_it = workflow({"id": "look", "type": "tool", "tool": "domain_reputation", "input": {"domain": "$input.who"}})
    assert validate_definition(ctx, DocumentInput(kind="workflow", document=uses_it)).errors == [
        "steps.0.tool: unknown tool 'domain_reputation'"]


@pytest.mark.parametrize(("change", "problem"), [
    ({"name": "greet"}, "name: a tool named 'greet' is already registered"),
    ({"input_schema": {"type": "object", "properties": {"domain": {"type": "string", "maxLength": 10**30}}}},
     "input_schema: could not be turned into a model"),
    ({"input_schema": {"type": "object", "properties": {"domain": {"type": "string", "format": "hostname"}}}},
     "input_schema.properties.domain"),
    ({"output_schema": {"type": "string"}}, "output_schema: must be a JSON Schema object"),
    ({"example": {"input": {"domain": 7}, "output": {"verdict": "clean"}}},
     r"example\.input\.domain: .* \(it does not match input_schema\)"),
    ({"example": {"input": {"domain": "example.test"}, "output": {"verdict": "fine"}}},
     r"example\.output\.verdict: .* \(it does not match output_schema\)"),
    ({"example": {"input": {"domain": "example.test"}, "output": {"verdict": "clean", "note": "x" * 20_000}},
      "output_schema": {"type": "object", "properties": {"verdict": {"type": "string"}, "note": {"type": "string"}}}},
     "longer than 20000 characters"),
    ({"considered": [{"tool": "nope", "why_not": "x"}]}, "considered: no tool named 'nope'"),
])
def test_a_tool_request_is_refused_when_the_tool_exists_or_the_spec_does_not_hold_together(session_factory, change,
                                                                                         problem):
    with pytest.raises(ToolError, match=problem):
        request_tool(context(session_factory), ToolRequestInput(**{**LOOKUP, **change}))
    with session_factory() as session:
        assert get_draft(session, 1) is None


def test_a_refused_tool_request_names_every_problem_at_once(session_factory):
    wrong = {**LOOKUP, "name": "greet", "considered": [{"tool": "nope", "why_not": "x"}],
             "input_schema": {"type": "string"}, "example": {"input": {}, "output": {"verdict": 3, "extra": 1}}}
    with pytest.raises(ToolError) as refused:
        request_tool(context(session_factory), ToolRequestInput(**wrong))
    message = str(refused.value)
    for part in ("name: a tool named 'greet'", "considered: no tool named 'nope'", "input_schema: must be",
                 "example.output.verdict:", "example.output.extra:"):
        assert part in message, part


def test_a_tool_request_filed_by_an_agent_step_records_its_run_and_whoever_started_it(session_factory):
    registry = make_registry()
    register_assistant_tools(registry, session_factory, Caps())
    with session_factory() as session:
        version, _ = save_workflow(session, validate_workflow(GREETING, registry, Caps()), "someone", NOW)
        run = queue_run(session, version, {"who": "x"}, started_by="ana", token_budget=100, now=NOW)
    names = [tool.name for tool in registry]

    output = registry.get("request_tool").run(ToolRequestInput(**LOOKUP), ToolContext(run_id=run.id, step_id="assist"))

    with session_factory() as session:
        (draft,) = drafts_for_run(session, run.id)
        assert (draft.id, draft.kind, draft.author, draft.slug) == (output.draft_id, "tool_request", "ana", "domain_reputation")
    assert [tool.name for tool in registry] == names  # filing a request registers nothing


def test_a_tool_request_needs_a_tool_name_and_bounded_text():
    for change in ({"name": "Domain-Reputation"}, {"name": "x" * 64}, {"purpose": ""}, {"reaches": "r" * 501},
                   {"considered": [{"tool": "greet", "why_not": "x"}] * 11}, {"note": "😀" * 300}):
        with pytest.raises(ValueError):
            ToolRequestInput(**{**LOOKUP, **change})


FINDING = workflow({"id": "find", "type": "skill", "skill": "find-behaviours", "input": {"text": "$input.who"}})


def test_a_workflow_is_checked_against_the_skill_drafts_it_names_and_says_to_save_them_first(session_factory):
    ctx = AssistantContext(session_factory, make_registry(), Caps(), "analyst", clock=lambda: NOW)
    skill = save_draft(ctx, DraftInput(kind="skill", document=BEHAVIOURS_SKILL))

    alone = validate_definition(ctx, DocumentInput(kind="workflow", document=FINDING))
    assert (alone.valid, alone.errors) == (False, ["steps.0.skill: no saved skill 'find-behaviours'"])
    assert validate_definition(ctx, DocumentInput(kind="workflow", document=FINDING,
                                                  skill_drafts=[skill.draft_id])).valid

    saved = save_draft(ctx, DraftInput(kind="workflow", document=FINDING, skill_drafts=[skill.draft_id]))
    assert f"skill draft #{skill.draft_id} ('find-behaviours')" in saved.note
    assert "save that first" in saved.note
    assert counts(session_factory) == (0, 0)  # neither draft is a version


def test_a_skill_draft_wins_over_the_saved_skill_of_the_same_slug(session_factory):
    with session_factory() as session:
        save_skill(session, validate_skill(BEHAVIOURS_SKILL), "someone", NOW)
    ctx = context(session_factory)
    changed = {**BEHAVIOURS_SKILL, "input_schema": {"type": "object", "properties": {"words": {"type": "string"}},
                                                    "required": ["words"]}}
    skill = save_draft(ctx, DraftInput(kind="skill", document=changed))
    uses_words = workflow({"id": "find", "type": "skill", "skill": "find-behaviours", "input": {"words": "$input.who"}})

    assert not validate_definition(ctx, DocumentInput(kind="workflow", document=uses_words)).valid
    assert validate_definition(ctx, DocumentInput(kind="workflow", document=uses_words,
                                                  skill_drafts=[skill.draft_id])).valid
    unused = save_draft(ctx, DraftInput(kind="workflow", document=GREETING, skill_drafts=[skill.draft_id]))
    assert "skill draft" not in unused.note  # it names only the drafts the workflow uses


def test_a_workflow_drafted_against_a_changed_skill_says_it_runs_the_saved_version_until_that_is_saved(session_factory):
    with session_factory() as session:
        save_skill(session, validate_skill(BEHAVIOURS_SKILL), "someone", NOW)
    ctx = context(session_factory)
    skill = save_draft(ctx, DraftInput(kind="skill", document={**BEHAVIOURS_SKILL, "instructions": "List them all."}))

    saved = save_draft(ctx, DraftInput(kind="workflow", document=FINDING, skill_drafts=[skill.draft_id]))
    assert "a change to saved version 1" in saved.note and "runs with version 1" in saved.note
    assert "refused" not in saved.note
    with session_factory() as session:  # as the note says: the workflow saves against the saved skill
        save_workflow(session, validate_workflow(FINDING, make_registry(), Caps(),
                                                 skills=lambda slug: latest_skill(session, slug)), "someone", NOW)


def test_a_stored_skill_draft_that_no_longer_parses_is_a_problem_not_a_crash(session_factory):
    ctx = context(session_factory)
    draft_id = save_draft(ctx, DraftInput(kind="skill", document=BEHAVIOURS_SKILL)).draft_id
    with session_factory() as session:
        stored = get_draft(session, draft_id)
        stored.document = {**stored.document, "model_tier": "enormous"}
        session.commit()

    (problem,) = validate_definition(ctx, DocumentInput(kind="workflow", document=FINDING, skill_drafts=[draft_id])).errors
    assert problem.startswith(f"skill_drafts: draft #{draft_id} no longer validates (")


def test_skill_drafts_must_be_this_authors_skill_drafts_one_per_slug_and_only_for_a_workflow(session_factory):
    ctx = context(session_factory)
    other = AssistantContext(session_factory, make_registry(), Caps(), "someone-else")
    mine = save_draft(ctx, DraftInput(kind="skill", document=BEHAVIOURS_SKILL)).draft_id
    again = save_draft(ctx, DraftInput(kind="skill", document=BEHAVIOURS_SKILL)).draft_id
    theirs = save_draft(other, DraftInput(kind="skill", document=BEHAVIOURS_SKILL)).draft_id
    flow = save_draft(ctx, DraftInput(kind="workflow", document=GREETING)).draft_id

    def errors(kind, document, ids):
        return validate_definition(ctx, DocumentInput(kind=kind, document=document, skill_drafts=ids)).errors

    assert errors("workflow", FINDING, [999]) == ["skill_drafts: no draft #999"]
    assert errors("workflow", FINDING, [flow]) == [f"skill_drafts: draft #{flow} is a workflow, not a skill"]
    assert errors("workflow", FINDING, [theirs]) == [f"skill_drafts: draft #{theirs} was not drafted for analyst"]
    assert errors("workflow", FINDING, [mine, again]) == [
        f"skill_drafts: drafts #{mine} and #{again} are both the skill 'find-behaviours'; name one"]
    assert errors("skill", BEHAVIOURS_SKILL, [mine]) == ["skill_drafts: only a workflow is checked against skill drafts"]
    with pytest.raises(ToolError, match="Not saved; fix these and call save_draft again: skill_drafts: no draft #999"):
        save_draft(ctx, DraftInput(kind="workflow", document=FINDING, skill_drafts=[999]))


def test_a_run_is_proposed_for_a_person_to_start_and_nothing_is_queued(session_factory):
    registry = make_registry()
    with session_factory() as session:
        save_workflow(session, validate_workflow(GREETING, registry, Caps()), "someone", NOW)
        save_workflow(session, validate_workflow({**GREETING, "description": "Second."}, registry, Caps()), "someone", NOW)
    ctx = AssistantContext(session_factory, registry, Caps(), "analyst", run_id=None, clock=lambda: NOW)
    before = counts(session_factory)

    proposed = propose_run(ctx, ProposeRunInput(workflow="greeting", input={"who": "Ana"}, note="  Greets Ana.  "))

    assert (proposed.workflow, proposed.version, proposed.input) == ("greeting", 2, {"who": "Ana"})
    assert "a person starts it" in proposed.note and "you cannot" in proposed.note
    with session_factory() as session:
        draft = get_draft(session, proposed.draft_id)
        assert (draft.kind, draft.slug, draft.name, draft.base_version, draft.author, draft.note) == (
            "run_request", "greeting", "Greeting", 2, "analyst", "Greets Ana.")
        assert draft.document == {"kind": "run_request", "workflow": "greeting", "version": 2, "input": {"who": "Ana"}}
    assert counts(session_factory) == before  # no run, no version


def test_a_proposal_that_would_not_run_is_refused_with_its_problems(session_factory):
    registry = make_registry()
    with session_factory() as session:
        save_workflow(session, validate_workflow(GREETING, registry, Caps()), "someone", NOW)
    ctx = context(session_factory, registry)

    with pytest.raises(ToolError, match="No saved workflow 'nope'"):
        propose_run(ctx, ProposeRunInput(workflow="nope"))
    with pytest.raises(ToolError, match="Not proposed: input.who"):
        propose_run(ctx, ProposeRunInput(workflow="greeting", input={}))

    refusing = AssistantContext(session_factory, registry, Caps(), "analyst",
                                run_refusal=lambda definition: f"'{definition.slug}' is not offered here")
    with pytest.raises(ToolError, match="Not proposed: 'greeting' is not offered here"):
        propose_run(refusing, ProposeRunInput(workflow="greeting", input={"who": "Ana"}))

    without_greet = make_registry()
    without_greet._tools.pop("greet")
    with pytest.raises(ToolError, match="version 1 no longer fits today's skills or tools"):
        propose_run(context(session_factory, without_greet), ProposeRunInput(workflow="greeting", input={"who": "Ana"}))
    with pytest.raises(ToolError) as both:  # a bad input and a stale version: both at once
        propose_run(context(session_factory, without_greet), ProposeRunInput(workflow="greeting", input={}))
    assert "input.who" in str(both.value) and "version 1 no longer fits" in str(both.value)
    with session_factory() as session:
        assert get_draft(session, 1) is None


def test_the_host_refusal_reaches_proposals_made_by_an_agent_step(session_factory):
    registry = make_registry()
    with session_factory() as session:
        save_workflow(session, validate_workflow(GREETING, registry, Caps()), "someone", NOW)
    register_assistant_tools(registry, session_factory, Caps(), author_of_run=lambda run_id: "ana",
                             run_refusal=lambda definition: "never here")
    with pytest.raises(ToolError, match="never here"):
        registry.get("propose_run").run(ProposeRunInput(workflow="greeting", input={"who": "Ana"}),
                                        ToolContext(run_id=7, step_id="assist"))

