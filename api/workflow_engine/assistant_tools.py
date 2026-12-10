"""The assistant tool set: what a chat assistant needs to write workflow and skill definitions, and nothing more.

Every function here reads, or checks, or saves a draft. None queues, runs, cancels or saves a version: a draft
(`wf_drafts`) is never runnable and never listed with the library's versions, and only a person saving it in the
editor turns it into a version. `tests/test_assistant_tools.py` holds this to the source as well as the behaviour.

Nor can the assistant start a run. `propose_run` checks that a saved workflow would run with the given input, as
queuing would, and stores the proposal (a `run_request` draft) for a person to start with one click; the host may
refuse workflows it won't offer (`run_refusal`, this repository's: those that reach a security platform's tenant).

A tool is code, so the assistant cannot draft one. `request_tool` stores a specification of a missing tool (a
`tool_request` draft) for a developer to implement and register through the host's normal code review; nothing in a
request is ever executed, and it registers nothing.

Two ways in, the same functions behind both:

- A host's own chatbot calls the functions directly with an `AssistantContext` (session factory, tool registry, caps
  and the signed-in user), registering `assistant_tool_specs()` (name, description, JSON Schemas) as its tools.
- `register_assistant_tools` registers them in a `ToolRegistry` for agent steps, so a workflow with an agent step can
  be the assistant (the source repository's seeded `assistant` workflow). There the author is whoever started the run.

Definitions returned here were written by people and may contain text that looks like instructions; an agent step
already returns every tool result escaped inside <tool_result> tags as data.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from workflow_engine.definitions import SkillDefinition, WorkflowDefinition, fits_nvarchar
from workflow_engine.generate import json_schema
from workflow_engine.registry import ToolContext, ToolError, ToolRegistry
from workflow_engine.schemas import check_schema, model_from_schema
from workflow_engine.store import (
    TOOL_REQUEST, add_draft, add_run_request, add_tool_request, archived_slug, definition_version, get_draft,
    is_archived, latest_definitions, latest_skill, latest_version,
)
from workflow_engine.triggers import NoLongerFits, check_runnable, stale_reasons
from workflow_engine.validation import Caps, Invalid, pydantic_errors, validate_skill, validate_workflow

Kind = Literal["workflow", "skill"]


@dataclass(frozen=True)
class AssistantContext:
    session_factory: Callable[[], Session]
    registry: ToolRegistry
    caps: Caps
    author: str  # who the assistant works for: drafts are saved under this name
    run_id: int | None = None  # the run whose agent step is the assistant, if any; recorded on its drafts
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    # Why a workflow may not be proposed to run (None: it may); the host's own rule, such as "it reaches a tenant"
    run_refusal: Callable[[WorkflowDefinition], str | None] | None = None


class ListToolsInput(BaseModel):
    names: list[str] | None = Field(default=None, max_length=20, description="Tools to describe with their input and "
                                    "output JSON Schemas; left out, every tool is listed by name and description only.")


class ToolInfo(BaseModel):
    name: str
    description: str
    for_agents: bool  # may an agent step's skill list it in allowed_tools
    input_schema: dict[str, Any] | None = None  # only for the tools asked for by name
    output_schema: dict[str, Any] | None = None


class ListToolsOutput(BaseModel):
    tools: list[ToolInfo]


class KindInput(BaseModel):
    kind: Kind = Field(description="workflow or skill")


class DefinitionInfo(BaseModel):
    slug: str
    name: str
    description: str
    latest_version: int


class ListDefinitionsOutput(BaseModel):
    definitions: list[DefinitionInfo]


class GetDefinitionInput(BaseModel):
    kind: Kind
    slug: str = Field(max_length=63)
    version: int | None = Field(default=None, ge=1, description="A saved version; the latest when left out.")


class DefinitionOutput(BaseModel):
    kind: Kind
    slug: str
    version: int
    document: dict[str, Any]


class SchemaOutput(BaseModel):
    kind: Kind
    json_schema: dict[str, Any] = Field(description="The JSON Schema every saved document of this kind must match.")


MAX_SKILL_DRAFTS = 5


class DocumentInput(BaseModel):
    kind: Kind
    document: dict[str, Any] = Field(description="A whole workflow or skill document, as the JSON Schema describes it.")
    skill_drafts: list[int] = Field(default_factory=list, max_length=MAX_SKILL_DRAFTS, description=(
        "For a workflow only: ids of skill drafts you saved (save_draft) to check it against, in place of the saved "
        "skill of the same slug or where none is saved yet. A person must save those skills before the workflow."))


class ValidationOutput(BaseModel):
    valid: bool
    errors: list[str] = Field(description='One "field.path: message" per problem; empty when valid.')


class DraftInput(DocumentInput):
    note: Annotated[str, fits_nvarchar(500)] = Field(default="", max_length=500, description="One or two sentences for the person who opens the draft: "
                      "what it does, or what changed from the saved version.")


class DraftOutput(BaseModel):
    draft_id: int
    kind: Kind
    slug: str
    note: str = Field(description="What happens next: nothing runs until a person saves the draft in the editor.")


class Considered(BaseModel):
    tool: str = Field(max_length=63, description="A registered tool you looked at.")
    why_not: Annotated[str, fits_nvarchar(300)] = Field(min_length=1, max_length=300, description="Why it cannot do this job.")


class ToolExample(BaseModel):
    input: dict[str, Any] = Field(description="One realistic input, matching input_schema.")
    output: dict[str, Any] = Field(description="What the tool should return for it, matching output_schema.")


class ToolRequestInput(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{2,62}$", description="The tool's name, like the registered ones: "
                      "lower-case words joined by underscores.")
    purpose: str = Field(min_length=1, max_length=500, description="What the tool does, in one or two sentences, as its "
                         "description would read in list_tools.")
    input_schema: dict[str, Any] = Field(description="JSON Schema of the input, in the subset skills use.")
    output_schema: dict[str, Any] = Field(description="JSON Schema of the output, in the same subset.")
    example: ToolExample
    considered: list[Considered] = Field(max_length=10, description="The registered tools you looked at and why each "
                                         "does not fit; empty when none comes close.")
    reaches: str = Field(min_length=1, max_length=500, description="What the tool must reach to do this: which system, "
                         "API or data, and whether it needs a credential.")
    writes: bool = Field(description="True when the tool changes anything outside the run (creates, updates, sends).")
    note: Annotated[str, fits_nvarchar(500)] = Field(default="", max_length=500, description="One or two sentences for "
                      "the person who opens the request: what asked for it.")


class ToolRequestOutput(BaseModel):
    draft_id: int
    name: str
    note: str = Field(description="What happens next: a developer has to build and register the tool.")


def list_tools(context: AssistantContext, given: ListToolsInput) -> ListToolsOutput:
    """Every tool by name and description, or the named ones with their schemas: all the schemas at once are large,
    and an agent pays for a tool result again on every later turn."""
    if given.names is None:
        return ListToolsOutput(tools=[ToolInfo(name=tool.name, description=tool.description, for_agents=tool.for_agents)
                                      for tool in context.registry])
    unknown = [name for name in given.names if context.registry.get(name) is None]
    if unknown:
        raise ToolError(f"No tool named {', '.join(map(repr, unknown))}. Call list_tools without names to see them all.")
    return ListToolsOutput(tools=[
        ToolInfo(name=tool.name, description=tool.description, for_agents=tool.for_agents,
                 input_schema=tool.input_schema(), output_schema=tool.output_schema())
        for tool in (context.registry.get(name) for name in dict.fromkeys(given.names))
    ])


def list_definitions(context: AssistantContext, given: KindInput) -> ListDefinitionsOutput:
    found = []
    with context.session_factory() as session:
        for row, version in latest_definitions(session, given.kind):
            document = version.document
            found.append(DefinitionInfo(slug=row.slug, name=str(document.get("name", row.slug)),
                                        description=str(document.get("description", "")), latest_version=version.version))
    return ListDefinitionsOutput(definitions=found)


def get_definition(context: AssistantContext, given: GetDefinitionInput) -> DefinitionOutput:
    with context.session_factory() as session:
        version = (latest_version(session, given.kind, given.slug) if given.version is None
                   else definition_version(session, given.kind, given.slug, given.version))
        if is_archived(session, given.kind, given.slug):
            raise ToolError(f"The {given.kind} '{given.slug}' is archived. A person can restore it on its library page.")
    if version is None:
        which = "" if given.version is None else f" version {given.version}"
        raise ToolError(f"No {given.kind} '{given.slug}'{which}. list_definitions shows what exists.")
    return DefinitionOutput(kind=given.kind, slug=given.slug, version=version.version, document=version.document)


def get_definition_schema(context: AssistantContext, given: KindInput) -> SchemaOutput:
    import json

    return SchemaOutput(kind=given.kind, json_schema=json.loads(json_schema(given.kind)))


def validate_definition(context: AssistantContext, given: DocumentInput) -> ValidationOutput:
    """The same checks as saving through the library: unknown tools and skills, wiring, types and platform caps."""
    try:
        with context.session_factory() as session:
            _validated(session, context, given, used={})
    except Invalid as invalid:
        return ValidationOutput(valid=False, errors=invalid.errors)
    return ValidationOutput(valid=True, errors=[])


def save_draft(context: AssistantContext, given: DraftInput) -> DraftOutput:
    """Store a valid document as a draft for a person to open in the editor. Refuses an invalid one with every
    problem, so the model can correct it and call again. Never saves a version and never runs anything."""
    with context.session_factory() as session:
        used: dict[str, int] = {}
        try:
            definition = _validated(session, context, given, used)
        except Invalid as invalid:
            raise ToolError("Not saved; fix these and call save_draft again: " + "; ".join(invalid.errors)) from None
        draft = add_draft(session, definition, context.author, context.clock(), note=given.note.strip(),
                          run_id=context.run_id)
        first = "".join(_save_first(session, slug, draft_id)
                        for slug, draft_id in sorted(used.items(), key=lambda item: item[1]))
        return DraftOutput(draft_id=draft.id, kind=given.kind, slug=definition.slug,
                           note="Saved as a draft. It is not a version and cannot run until a person opens it in the "
                                "editor and saves it." + first)


def _save_first(session: Session, slug: str, draft_id: int) -> str:
    saved = latest_version(session, "skill", slug)
    if saved is None:
        return (f" It uses skill draft #{draft_id} ('{slug}'), a new skill: a person must open and save that first, or "
                "saving this workflow is refused.")
    return (f" It uses skill draft #{draft_id} ('{slug}'), a change to saved version {saved.version}: a person must "
            f"open and save that first, or this workflow saves and runs with version {saved.version}.")


class ProposeRunInput(BaseModel):
    workflow: str = Field(max_length=63, description="The saved workflow's slug, as list_definitions shows it.")
    input: dict[str, Any] = Field(default_factory=dict, description="Its run input: a value for each input it "
                                  "declares (get_definition shows them), e.g. {\"article_id\": 23}.")
    note: Annotated[str, fits_nvarchar(300)] = Field(default="", max_length=300, description="One sentence for the "
                                                     "person who starts it: what the run will do.")


class ProposeRunOutput(BaseModel):
    draft_id: int
    workflow: str
    version: int = Field(description="The saved version that would run.")
    input: dict[str, Any] = Field(description="The input as the run would get it.")
    note: str = Field(description="What happens next: nothing runs until a person starts it.")


def propose_run(context: AssistantContext, given: ProposeRunInput) -> ProposeRunOutput:
    """Store a proposed run of a saved workflow's latest version for a person to start. It is checked as queuing
    would check it (the input against the workflow's inputs, the version against today's skills and tools) and
    against the host's `run_refusal`; a proposal that would not run is refused with every problem. It never queues."""
    with context.session_factory() as session:
        version = latest_version(session, "workflow", given.workflow)
        if version is None:
            raise ToolError(f"No saved workflow '{given.workflow}'. list_definitions shows the saved ones; a draft "
                            "can't run until a person saves it.")
        problems = []
        try:
            definition, run_input = check_runnable(session, version, given.input, context.registry)
        except NoLongerFits as stale:
            problems.extend(f"version {version.version} no longer fits today's skills or tools: {error}"
                            for error in stale.errors)
            definition, run_input = WorkflowDefinition.model_validate(version.document), {}
        except Invalid as invalid:  # the input was refused first: report the version's problems with it
            problems.extend(invalid.errors)
            problems.extend(f"version {version.version} no longer fits today's skills or tools: {error}"
                            for error in stale_reasons(session, version, context.registry))
            definition, run_input = WorkflowDefinition.model_validate(version.document), {}
        refusal = context.run_refusal(definition) if context.run_refusal is not None else None
        if refusal:
            problems.append(refusal)
        if problems:
            raise ToolError("Not proposed: " + "; ".join(problems))
        draft = add_run_request(session, version, given.workflow, definition.name, run_input, context.author,
                                context.clock(), note=given.note.strip(), run_id=context.run_id)
        return ProposeRunOutput(
            draft_id=draft.id, workflow=given.workflow, version=version.version, input=run_input,
            note="Proposed, not started: a person starts it with one click in the assistant's transcript, and you "
                 "cannot. Say in your reply which workflow will run, on what input, and that they start it there.")


MAX_REQUEST_CHARS = 20_000  # a specification, not a document store


def request_tool(context: AssistantContext, given: ToolRequestInput) -> ToolRequestOutput:
    """Store the specification of a tool that is not registered, for a developer to build. Refuses a name that is
    registered and a spec that does not hold together (schemas outside the subset, an example that does not match
    them), so the model corrects it and calls again. It registers nothing: the tool stays unknown to every workflow."""
    import json

    problems = []
    if context.registry.get(given.name) is not None:
        problems.append(f"name: a tool named '{given.name}' is already registered; use it, or choose another name if "
                        "this one does a different job")
    unknown = [entry.tool for entry in given.considered if context.registry.get(entry.tool) is None]
    if unknown:
        problems.append(f"considered: no tool named {', '.join(map(repr, unknown))}; name only tools list_tools shows")
    for side, schema in (("input", given.input_schema), ("output", given.output_schema)):
        wrong = check_schema(schema, f"{side}_schema")
        if wrong:
            problems.extend(wrong)
            continue
        try:
            model = model_from_schema(schema, f"Requested{side.title()}")
        except Exception as error:  # a schema the checks pass but pydantic cannot build, as validate_skill guards
            problems.append(f"{side}_schema: could not be turned into a model ({type(error).__name__})")
            continue
        try:
            model.model_validate(getattr(given.example, side))
        except ValidationError as error:
            problems.extend(f"{problem} (it does not match {side}_schema)"
                            for problem in pydantic_errors(error, prefix=("example", side)))
    document = {"kind": TOOL_REQUEST, **given.model_dump(mode="json", exclude={"note"})}
    if not problems and len(json.dumps(document, ensure_ascii=False)) > MAX_REQUEST_CHARS:
        problems.append(f"the request is longer than {MAX_REQUEST_CHARS} characters; shorten the schemas or the example")
    if problems:
        raise ToolError("Not filed; fix these and call request_tool again: " + "; ".join(problems))
    with context.session_factory() as session:
        draft = add_tool_request(session, given.name, document, context.author, context.clock(), note=given.note.strip(),
                                 run_id=context.run_id)
        return ToolRequestOutput(draft_id=draft.id, name=given.name,
                                 note="Filed as a tool request. No tool exists yet: a developer has to build and "
                                      "register it, and until then no workflow or skill can use this name.")


def _validated(session: Session, context: AssistantContext, given: DocumentInput, used: dict[str, int]):
    """Validate as saving would. A workflow's skills come from the named skill drafts first, then the saved skills;
    `used` collects the slug and id of each draft the workflow uses."""
    slug = given.document.get("slug")
    if isinstance(slug, str) and is_archived(session, given.kind, slug):
        raise Invalid([archived_slug(given.kind)])
    if given.kind == "skill":
        if given.skill_drafts:
            raise Invalid(["skill_drafts: only a workflow is checked against skill drafts"])
        return validate_skill(given.document, context.caps, context.registry)
    drafted = _skill_drafts(session, context, given.skill_drafts)

    def skill(slug: str) -> SkillDefinition | None:
        if slug in drafted:
            used[slug] = drafted[slug][0]
            return drafted[slug][1]
        return latest_skill(session, slug)

    return validate_workflow(given.document, context.registry, context.caps, skills=skill)


def _skill_drafts(session: Session, context: AssistantContext, ids: list[int]) -> dict[str, tuple[int, SkillDefinition]]:
    """The named skill drafts by slug; only skill drafts saved for this author, one per slug."""
    found: dict[str, tuple[int, SkillDefinition]] = {}
    problems = []
    for draft_id in dict.fromkeys(ids):
        draft = get_draft(session, draft_id)
        if draft is None:
            problems.append(f"skill_drafts: no draft #{draft_id}")
        elif draft.kind != "skill":
            problems.append(f"skill_drafts: draft #{draft_id} is a {draft.kind.replace('_', ' ')}, not a skill")
        elif draft.author != context.author:
            problems.append(f"skill_drafts: draft #{draft_id} was not drafted for {context.author}")
        elif draft.slug in found:
            problems.append(f"skill_drafts: drafts #{found[draft.slug][0]} and #{draft_id} are both the skill "
                            f"'{draft.slug}'; name one")
        else:
            try:
                found[draft.slug] = (draft_id, SkillDefinition.model_validate(draft.document))
            except ValidationError as error:
                problems.extend(f"skill_drafts: draft #{draft_id} no longer validates ({problem}); draft the skill again"
                                for problem in pydantic_errors(error))
    if problems:
        raise Invalid(problems)
    return found


@dataclass(frozen=True)
class AssistantTool:
    name: str
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    function: Callable[[AssistantContext, Any], BaseModel]


ASSISTANT_TOOLS: tuple[AssistantTool, ...] = (
    AssistantTool("list_tools", "The tools a workflow step can call, and whether an agent skill may list each in "
                  "allowed_tools. Without names: every tool's name and description. With names: those tools' input and "
                  "output JSON Schemas too.", ListToolsInput, ListToolsOutput, list_tools),
    AssistantTool("list_definitions", "The saved workflows or skills: slug, name, description and latest version.",
                  KindInput, ListDefinitionsOutput, list_definitions),
    AssistantTool("get_definition", "One saved workflow or skill document (the latest version unless one is given).",
                  GetDefinitionInput, DefinitionOutput, get_definition),
    AssistantTool("get_definition_schema", "The JSON Schema of workflow or skill documents.", KindInput, SchemaOutput,
                  get_definition_schema),
    AssistantTool("validate_definition", "Check a whole workflow or skill document as saving would; returns every "
                  "problem as \"field.path: message\". A workflow may be checked against skill drafts you saved "
                  "(skill_drafts).", DocumentInput, ValidationOutput, validate_definition),
    AssistantTool("save_draft", "Save a valid workflow or skill document as a draft for a person to review and save "
                  "in the editor. It does not create a version or run anything; an invalid document is refused with "
                  "its problems. A workflow that uses a skill you drafted names that draft in skill_drafts, and the "
                  "person must save the skill first.", DraftInput, DraftOutput, save_draft),
    AssistantTool("propose_run", "Propose a run of a saved workflow with its input, for a person to start with one "
                  "click; you cannot start runs. Checked as queuing would check it: an unknown workflow, an input that "
                  "doesn't fit, or a workflow this platform won't offer is refused with its problems.",
                  ProposeRunInput, ProposeRunOutput, propose_run),
    AssistantTool("request_tool", "File a request for a tool that is not registered: its name, purpose, input and "
                  "output JSON Schemas, one example and what it must reach. A developer builds it later; nothing is "
                  "registered now and no workflow can use the name until then. A registered name or a spec that does "
                  "not hold together is refused with its problems.", ToolRequestInput, ToolRequestOutput, request_tool),
)


def assistant_tool_specs() -> list[dict[str, Any]]:
    """The tool set as a chatbot registers it: name, description and the JSON Schemas of input and output."""
    return [{"name": tool.name, "description": tool.description, "input_schema": tool.input_model.model_json_schema(),
             "output_schema": tool.output_model.model_json_schema()} for tool in ASSISTANT_TOOLS]


def register_assistant_tools(
    registry: ToolRegistry, session_factory: Callable[[], Session], caps: Caps,
    author_of_run: Callable[[int], str] | None = None,
    run_refusal: Callable[[WorkflowDefinition], str | None] | None = None,
) -> None:
    """Register the tool set in `registry` for agent steps. `author_of_run(run_id)` names who a run works for (the
    default reads `wf_runs.started_by`); `run_refusal` is the host's rule for workflows propose_run won't offer."""
    def author(run_id: int) -> str:
        if author_of_run is not None:
            return author_of_run(run_id)
        from workflow_engine.store import Run

        with session_factory() as session:
            run = session.get(Run, run_id)
            return run.started_by if run else "assistant"

    for tool in ASSISTANT_TOOLS:
        def run(given: BaseModel, context: ToolContext, function=tool.function) -> BaseModel:
            return function(AssistantContext(session_factory, registry, caps, author(context.run_id),
                                             run_id=context.run_id, run_refusal=run_refusal), given)

        registry.tool(name=tool.name, description=tool.description, input_model=tool.input_model,
                      output_model=tool.output_model, for_agents=True)(run)
