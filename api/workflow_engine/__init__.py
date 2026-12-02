"""Workflow engine: definitions, validation, storage and execution of workflows built from registered tools.

Portable by design. This package imports nothing from the host application (a test enforces it); the host supplies
tools, a SQLAlchemy session factory, an identity string and limits. See PORTING.md before moving it.
"""

from workflow_engine.definitions import FORMAT_VERSION, WorkflowDefinition
from workflow_engine.registry import Tool, ToolContext, ToolError, ToolRegistry
from workflow_engine.runner import RunnerSettings, claim_and_run_next
from workflow_engine.store import EngineBase, VersionConflict
from workflow_engine.validation import Caps, Invalid, validate_run_input, validate_workflow

__all__ = [
    "FORMAT_VERSION", "Caps", "EngineBase", "Invalid", "RunnerSettings", "Tool", "ToolContext", "ToolError",
    "ToolRegistry", "VersionConflict", "WorkflowDefinition", "claim_and_run_next", "validate_run_input",
    "validate_workflow",
]
