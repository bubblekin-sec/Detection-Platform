"""The only place an LLM client is constructed. The enterprise provider switch happens here."""

from pydantic import BaseModel

from app.config import Settings
from app.llm.client import Effort, LLMClient, LLMError, LLMResult, LLMToolTurn, LLMUsage


class LLMNotConfigured(Exception):
    """Startup error with an actionable, secret-free message."""


class OfflineLLMClient:
    """LLM_PROVIDER=offline: lets the UI and worker run end to end without credentials or cost.

    It never calls a model; every stage fails with an explanatory message so nothing looks like real output.
    """

    provider = "offline"

    def complete_json[T: BaseModel](
        self,
        *,
        model: str,
        system: str,
        user: str,
        schema: type[T],
        effort: Effort | None = None,
        max_tokens: int = 16000,
        fallbacks: bool = False,
    ) -> LLMResult[T]:
        raise LLMError("LLM_PROVIDER is 'offline', so no model was called. Set LLM_PROVIDER and its key in api/.env.", systemic=True)

    def complete_with_tools(self, **kwargs) -> LLMToolTurn:
        raise LLMError("LLM_PROVIDER is 'offline', so no model was called. Set LLM_PROVIDER and its key in api/.env.", systemic=True)


MODEL_SETTINGS = ("relevance_model", "extraction_model", "rules_model", "workflow_fast_model", "workflow_strong_model")


def build_llm_client(settings: Settings) -> LLMClient:
    if settings.llm_provider == "offline":
        return OfflineLLMClient()
    if settings.llm_provider == "openai":
        missing = [name for name, value in (("OPENAI_BASE_URL", settings.openai_base_url),
                                            ("OPENAI_API_KEY", settings.openai_api_key)) if not _present(value)]
        if missing:
            raise LLMNotConfigured(f"{' and '.join(missing)} not set. Add them to api/.env (never commit the key), "
                                   "or set LLM_PROVIDER=offline to run without a model.")
        claude = [name.upper() for name in MODEL_SETTINGS if getattr(settings, name).startswith("claude-")]
        if claude:
            raise LLMNotConfigured(f"LLM_PROVIDER is 'openai' but {', '.join(claude)} still name Claude models. Set "
                                   "them to deployment names on the OpenAI-compatible endpoint.")
        from app.llm.openai_client import OpenAILLMClient

        return OpenAILLMClient(
            api_key=settings.openai_api_key.get_secret_value(), base_url=settings.openai_base_url,
            timeout_seconds=settings.llm_timeout_seconds, reasoning_effort=settings.openai_reasoning_effort,
        )
    if settings.llm_provider == "anthropic":
        if settings.anthropic_api_key is None or not settings.anthropic_api_key.get_secret_value().strip():
            raise LLMNotConfigured(
                "ANTHROPIC_API_KEY is not set. Add it to api/.env (never commit it), "
                "or set LLM_PROVIDER=offline to run without a model."
            )
        from app.llm.anthropic_client import AnthropicLLMClient

        return AnthropicLLMClient(
            api_key=settings.anthropic_api_key.get_secret_value(), timeout_seconds=settings.llm_timeout_seconds
        )
    raise LLMNotConfigured(f"Unknown LLM_PROVIDER '{settings.llm_provider}'. Use 'anthropic', 'openai' or 'offline'.")


def _present(value) -> bool:
    if value is None:
        return False
    text = value.get_secret_value() if hasattr(value, "get_secret_value") else value
    return bool(text.strip())


__all__ = ["LLMNotConfigured", "LLMUsage", "build_llm_client"]
