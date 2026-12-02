"""Workflow engine: definitions, validation, storage and execution of workflows built from tools and skills.

Portable by design. This package imports nothing from the host application (a test enforces it); the host supplies
tools, a model client, a detection catalog, a SQLAlchemy session factory, an identity string and limits. See
PORTING.md before moving it.
"""

from workflow_engine.builtin_tools import register_builtin_tools
from workflow_engine.catalog import CatalogEntry, CatalogHit, InMemoryCatalog, load_json_catalog
from workflow_engine.definitions import FORMAT_VERSION, SkillDefinition, WorkflowDefinition
from workflow_engine.ports import CatalogProvider, ModelClient, ModelError, ModelResult
from workflow_engine.registry import Tool, ToolContext, ToolError, ToolRegistry
from workflow_engine.runner import RunnerSettings, claim_and_run_next
from workflow_engine.store import EngineBase, VersionConflict
from workflow_engine.validation import Caps, Invalid, validate_run_input, validate_skill, validate_workflow

__all__ = [
    "FORMAT_VERSION", "Caps", "CatalogEntry", "CatalogHit", "CatalogProvider", "EngineBase", "InMemoryCatalog",
    "Invalid", "ModelClient", "ModelError", "ModelResult", "RunnerSettings", "SkillDefinition", "Tool", "ToolContext",
    "ToolError", "ToolRegistry", "VersionConflict", "WorkflowDefinition", "claim_and_run_next", "load_json_catalog",
    "register_builtin_tools", "validate_run_input", "validate_skill", "validate_workflow",
]
