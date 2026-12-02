"""The workflow engine's ModelClient, backed by this app's LLMClient (app/llm). Built only by the worker."""

from pydantic import BaseModel

from app.config import Settings
from app.llm.client import LLMClient, LLMError
from workflow_engine import ModelError, ModelResult
from workflow_engine.ports import Tier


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
