"""Which saved workflows the library assistant may propose to run (assistant authoring increment 9, decision 34).

The assistant never starts a run: `propose_run` (workflow_engine/assistant_tools.py) stores a proposal that a person
starts with one click. It still won't offer a workflow with a fixed step that reaches a security platform's tenant (a
saved hunting query, or a platform read in app/hunting/reads.py's PLATFORM_READ_TOOLS): those use the tenant's quota
and send text a person reviewed for a workflow they chose to run, so they stay click-to-run from the workflow's own
page. Nor does it offer one that looks indicators up in an outside service (LOOKUP_TOOLS, app/enrichment/: it sends
data off the network and uses a third party's limited quota). Agent steps need no check here, since none of these
tools is `for_agents`. Nor does it offer the assistant workflow itself, whose reply would never reach the transcript
that proposed it.
"""

from collections.abc import Callable, Iterator

from sqlalchemy.orm import Session, sessionmaker

from app.enrichment.tools import LOOKUP_TOOLS
from app.hunting.reads import PLATFORM_READ_TOOLS
from app.hunting.saved import latest_hunting_query
from app.workflows.assistant_cap import ASSISTANT_WORKFLOW
from workflow_engine.definitions import WorkflowDefinition


def _tool_steps(steps) -> Iterator[tuple[str, str]]:
    for step in steps:
        if getattr(step, "tool", None):
            yield step.id, step.tool
        yield from _tool_steps(getattr(step, "steps", None) or [])


def tenant_refusal(session_factory: sessionmaker[Session]) -> Callable[[WorkflowDefinition], str | None]:
    """The engine's `run_refusal` for this app: why a workflow can't be proposed (it reaches a tenant, or it is the
    assistant), else None. Only the first tenant step is named."""

    def refuse(definition: WorkflowDefinition) -> str | None:
        if definition.slug == ASSISTANT_WORKFLOW:  # its reply would never reach the transcript that proposed it
            return "the assistant workflow runs only from the assistant page; send the message there instead"
        with session_factory() as session:
            for step_id, tool in _tool_steps(definition.steps):
                if tool in LOOKUP_TOOLS:
                    return (f"step '{step_id}' calls '{tool}', which sends indicators to an outside service and uses "
                            "its quota, so the assistant doesn't offer it; the engineer starts it from the workflow's "
                            "page")
                if tool in PLATFORM_READ_TOOLS or latest_hunting_query(session, tool) is not None:
                    return (f"step '{step_id}' calls '{tool}', which queries a security platform's tenant, so the "
                            "assistant doesn't offer it; the engineer starts it from the workflow's page")
        return None

    return refuse
