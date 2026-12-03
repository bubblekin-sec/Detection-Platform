"""The workflow engine's ModelClient, backed by this app's LLMClient (app/llm). Built only by the worker."""

from pydantic import BaseModel

from app.config import Settings
from app.llm.client import LLMClient, LLMError, LLMTool, LLMToolResult, LLMToolTurn
from workflow_engine import ModelError, ModelResult
from workflow_engine.ports import AgentTurn, History, Tier, ToolCall, ToolSpec


class LLMModelClient:
    def __init__(self, llm: LLMClient, settings: Settings):
        self.llm = llm
        self.models = {"fast": (settings.workflow_fast_model, "low"),
                       "strong": (settings.workflow_strong_model, settings.workflow_strong_effort)}

    def complete_json(self, *, tier: Tier, system: str, user: str, schema: type[BaseModel], max_tokens: int) -> ModelResult:
        model, effort = self.models[tier]
        try:
            # Fallbacks as in the pipeline: articles about malware trip safety classifiers on some models.
            result = self.llm.complete_json(model=model, system=system, user=user, schema=schema, effort=effort,
                                            max_tokens=max_tokens, fallbacks=True)
        except LLMError as error:  # its message is safe to store and show (app/llm/client.py)
            usage = error.usage
            raise ModelError(str(error), input_tokens=usage.input_tokens if usage else 0,
                             output_tokens=usage.output_tokens if usage else 0) from None
        return ModelResult(output=result.output, model=result.model, input_tokens=result.usage.input_tokens,
                           output_tokens=result.usage.output_tokens)

    def call_tools(self, *, tier: Tier, system: str, user: str, history: History, tools: list[ToolSpec],
                   schema: type[BaseModel], final: bool, max_tokens: int) -> AgentTurn:
        model, effort = self.models[tier]
        # Each earlier reply carries the LLMToolTurn it came from (native), so the client can replay it unchanged.
        llm_history = [item.native if isinstance(item, AgentTurn) else
                       tuple(LLMToolResult(outcome.call_id, outcome.content, outcome.is_error) for outcome in item)
                       for item in history]
        try:
            turn: LLMToolTurn = self.llm.complete_with_tools(
                model=model, system=system, user=user, history=llm_history,
                tools=[LLMTool(spec.name, spec.description, spec.input_schema) for spec in tools], schema=schema,
                final=final, effort=effort, max_tokens=max_tokens)
        except LLMError as error:
            usage = error.usage
            raise ModelError(str(error), input_tokens=usage.input_tokens if usage else 0,
                             output_tokens=usage.output_tokens if usage else 0) from None
        return AgentTurn(calls=tuple(ToolCall(call.id, call.name, call.arguments) for call in turn.calls),
                         answer=turn.answer, model=turn.model, input_tokens=turn.usage.input_tokens,
                         output_tokens=turn.usage.output_tokens, native=turn)
