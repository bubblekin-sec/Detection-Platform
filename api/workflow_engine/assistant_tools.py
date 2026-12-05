"""The assistant tool set: what a chat assistant needs to write workflow and skill definitions, and nothing more.

Every function here reads, or checks, or saves a draft. None queues, runs, cancels or saves a version: a draft
(`wf_drafts`) is never runnable and never listed with the library's versions, and only a person saving it in the
editor turns it into a version. `tests/test_assistant_tools.py` holds this to the source as well as the behaviour.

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

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from workflow_engine.definitions import fits_nvarchar
from workflow_engine.generate import json_schema
from workflow_engine.registry import ToolContext, ToolError, ToolRegistry
from workflow_engine.store import Definition, add_draft, definition_version, latest_skill, latest_version
from workflow_engine.validation import Caps, Invalid, validate_skill, validate_workflow

Kind = Literal["workflow", "skill"]


@dataclass(frozen=True)
class AssistantContext:
    session_factory: Callable[[], Session]
    registry: ToolRegistry
    caps: Caps
    author: str  # who the assistant works for: drafts are saved under this name
    run_id: int | None = None  # the run whose agent step is the assistant, if any; recorded on its drafts
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)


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


class DocumentInput(BaseModel):
    kind: Kind
    document: dict[str, Any] = Field(description="A whole workflow or skill document, as the JSON Schema describes it.")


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
        for slug in session.scalars(select(Definition.slug).where(Definition.kind == given.kind).order_by(Definition.slug)):
            version = latest_version(session, given.kind, slug)
            if version is None:
                continue
            document = version.document
            found.append(DefinitionInfo(slug=slug, name=str(document.get("name", slug)),
                                        description=str(document.get("description", "")), latest_version=version.version))
    return ListDefinitionsOutput(definitions=found)


def get_definition(context: AssistantContext, given: GetDefinitionInput) -> DefinitionOutput:
    with context.session_factory() as session:
        version = (latest_version(session, given.kind, given.slug) if given.version is None
                   else definition_version(session, given.kind, given.slug, given.version))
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
            _validated(session, context, given)
    except Invalid as invalid:
        return ValidationOutput(valid=False, errors=invalid.errors)
    return ValidationOutput(valid=True, errors=[])


def save_draft(context: AssistantContext, given: DraftInput) -> DraftOutput:
    """Store a valid document as a draft for a person to open in the editor. Refuses an invalid one with every
    problem, so the model can correct it and call again. Never saves a version and never runs anything."""
    with context.session_factory() as session:
        try:
            definition = _validated(session, context, given)
        except Invalid as invalid:
            raise ToolError("Not saved; fix these and call save_draft again: " + "; ".join(invalid.errors)) from None
        draft = add_draft(session, definition, context.author, context.clock(), note=given.note.strip(),
                          run_id=context.run_id)
        return DraftOutput(draft_id=draft.id, kind=given.kind, slug=definition.slug,
                           note="Saved as a draft. It is not a version and cannot run until a person opens it in the "
                                "editor and saves it.")


def _validated(session: Session, context: AssistantContext, given: DocumentInput):
    if given.kind == "skill":
        return validate_skill(given.document, context.caps, context.registry)
    return validate_workflow(given.document, context.registry, context.caps,
                             skills=lambda slug: latest_skill(session, slug))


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
                  "problem as \"field.path: message\".", DocumentInput, ValidationOutput, validate_definition),
    AssistantTool("save_draft", "Save a valid workflow or skill document as a draft for a person to review and save "
                  "in the editor. It does not create a version or run anything; an invalid document is refused with "
                  "its problems.", DraftInput, DraftOutput, save_draft),
)


def assistant_tool_specs() -> list[dict[str, Any]]:
    """The tool set as a chatbot registers it: name, description and the JSON Schemas of input and output."""
    return [{"name": tool.name, "description": tool.description, "input_schema": tool.input_model.model_json_schema(),
             "output_schema": tool.output_model.model_json_schema()} for tool in ASSISTANT_TOOLS]


def register_assistant_tools(
    registry: ToolRegistry, session_factory: Callable[[], Session], caps: Caps,
    author_of_run: Callable[[int], str] | None = None,
) -> None:
    """Register the tool set in `registry` for agent steps. `author_of_run(run_id)` names who a run works for (the
    default reads `wf_runs.started_by`)."""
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
                                             run_id=context.run_id), given)

        registry.tool(name=tool.name, description=tool.description, input_model=tool.input_model,
                      output_model=tool.output_model, for_agents=True)(run)
