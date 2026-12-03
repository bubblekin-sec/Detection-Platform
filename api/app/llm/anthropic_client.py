"""Anthropic API provider (official SDK), with JSON-schema structured outputs.

Uses `messages.create` with `output_config.format` rather than `messages.parse`: `parse` validates the JSON while
building the response, so a refusal or truncation that leaves partial JSON would raise a pydantic error before
`stop_reason` could be checked. Here `stop_reason` is checked first, then the text is validated.
"""

import anthropic
import httpx2
from pydantic import BaseModel, ValidationError

from app.llm.client import (
    Effort,
    LLMError,
    LLMHistory,
    LLMRefusal,
    LLMResult,
    LLMTool,
    LLMToolCall,
    LLMToolTurn,
    LLMUsage,
)

MAX_ERROR_DETAIL = 300
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicLLMClient:
    provider = "anthropic"

    def __init__(
        self, *, api_key: str, timeout_seconds: float, max_retries: int = 2, http_client: httpx2.Client | None = None
    ) -> None:
        # The SDK retries connection errors, 408/409/429 and 5xx with backoff (max_retries).
        self._client = anthropic.Anthropic(
            api_key=api_key, timeout=timeout_seconds, max_retries=max_retries, http_client=http_client
        )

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
        output_config: dict = {"format": {"type": "json_schema", "schema": anthropic.transform_schema(schema)}}
        if effort:
            output_config["effort"] = effort
        request = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "output_config": output_config,
        }
        if fallbacks:
            # Threat content can trip safety classifiers; on a decline the API re-runs the request on a fallback
            # model chosen by refusal category ("default"), inside the same call.
            response = self._send(model, lambda: self._client.beta.messages.create(
                **request, betas=[FALLBACK_BETA], fallbacks="default"))
        else:
            response = self._send(model, lambda: self._client.messages.create(**request))

        spent = _usage(response)
        _check_stop(response, spent, max_tokens)
        # After a fallback, content holds the declined model's partial output, a fallback block, then the
        # served model's output: only text after the last fallback block is the answer.
        blocks = list(response.content)
        fallback_indexes = [index for index, block in enumerate(blocks) if block.type == "fallback"]
        answer_blocks = blocks[fallback_indexes[-1] + 1 :] if fallback_indexes else blocks
        text = next((block.text for block in answer_blocks if block.type == "text"), None)
        served_model, fallback_from = response.model, None
        if fallback_indexes:
            last = blocks[fallback_indexes[-1]]
            served_model, fallback_from = _model_of(last, "to"), _model_of(blocks[fallback_indexes[0]], "from")
        parsed = _parse(text, schema, spent, response.stop_reason)
        return LLMResult(
            output=parsed,
            model=served_model,
            fallback_from=fallback_from,
            usage=spent,
            request_id=response._request_id,
        )

    def complete_with_tools[T: BaseModel](
        self,
        *,
        model: str,
        system: str,
        user: str,
        history: LLMHistory,
        tools: list[LLMTool],
        schema: type[T],
        final: bool = False,
        effort: Effort | None = None,
        max_tokens: int = 16000,
    ) -> LLMToolTurn[T]:
        # Tools and structured output together: a reply either calls a tool (stop_reason "tool_use") or ends with
        # JSON text matching `schema`. Forced tool choice ("any"/"tool") is refused by current models, so the turn
        # limit is kept with tool choice "none" on the last turn instead. The tools are still sent: the API needs
        # their definitions to read earlier tool calls.
        messages: list[dict] = [{"role": "user", "content": user}]
        for item in history:
            if isinstance(item, LLMToolTurn):
                messages.append({"role": "assistant", "content": item.native})  # unchanged, thinking blocks included
            else:
                messages.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": result.call_id, "content": result.content,
                     "is_error": result.is_error} for result in item]})
        output_config: dict = {"format": {"type": "json_schema", "schema": anthropic.transform_schema(schema)}}
        if effort:
            output_config["effort"] = effort
        request: dict = {"model": model, "max_tokens": max_tokens, "system": system, "messages": messages,
                         "output_config": output_config}
        if tools:
            request["tools"] = [{"name": tool.name, "description": tool.description, "input_schema": tool.input_schema}
                                for tool in tools]
            request["tool_choice"] = {"type": "none"} if final else {"type": "auto", "disable_parallel_tool_use": True}
        response = self._send(model, lambda: self._client.messages.create(**request))

        spent = _usage(response)
        _check_stop(response, spent, max_tokens)
        native = [block.to_dict() for block in response.content]
        calls = tuple(LLMToolCall(id=block.id, name=block.name,
                                  arguments=block.input if isinstance(block.input, dict) else None)
                      for block in response.content if block.type == "tool_use")
        if calls:
            if final:
                raise LLMError("The model called a tool on its last turn, where it had to answer.", usage=spent)
            return LLMToolTurn(calls=calls, answer=None, model=response.model, usage=spent, native=native,
                               request_id=response._request_id)
        text = next((block.text for block in response.content if block.type == "text"), None)
        return LLMToolTurn(calls=(), answer=_parse(text, schema, spent, response.stop_reason), model=response.model,
                           usage=spent, native=native, request_id=response._request_id)

    def _send(self, model: str, create):
        """Make the request, turning SDK errors into LLMError with secret-free messages."""
        try:
            return create()
        except anthropic.AuthenticationError as error:
            raise LLMError("Anthropic rejected the API key (401). Check ANTHROPIC_API_KEY in api/.env.", systemic=True) from error
        except anthropic.PermissionDeniedError as error:
            raise LLMError(f"The API key is not allowed to use {model} (403): {_detail(error)}", systemic=True) from error
        except anthropic.NotFoundError as error:
            raise LLMError(f"Model {model} was not found (404). Check the model setting.", systemic=True) from error
        except anthropic.RateLimitError as error:
            raise LLMError("Rate limited by the Anthropic API (429) after retries.", retryable=True, systemic=True) from error
        except (anthropic.APITimeoutError, anthropic.APIConnectionError) as error:
            raise LLMError(f"Could not reach the Anthropic API: {type(error).__name__}.", retryable=True, systemic=True) from error
        except anthropic.APIStatusError as error:
            retryable = error.status_code >= 500
            raise LLMError(f"Anthropic API error {error.status_code}: {_detail(error)}", retryable=retryable, systemic=True) from error
        except anthropic.APIError as error:  # e.g. APIResponseValidationError
            raise LLMError(f"Unexpected response from the Anthropic API ({type(error).__name__}).") from error


def _usage(response) -> LLMUsage:
    usage = response.usage
    return LLMUsage(input_tokens=usage.input_tokens, output_tokens=usage.output_tokens,
                    cache_read_tokens=usage.cache_read_input_tokens or 0)


def _check_stop(response, spent: LLMUsage, max_tokens: int) -> None:
    if response.stop_reason == "refusal":
        category = getattr(response.stop_details, "category", None) if response.stop_details else None
        raise LLMRefusal(f"The model declined this request (category: {category or 'unspecified'}).", usage=spent)
    if response.stop_reason == "max_tokens":
        raise LLMError(f"The response hit the {max_tokens}-token limit before finishing.", usage=spent)


def _parse[T: BaseModel](text: str | None, schema: type[T], spent: LLMUsage, stop_reason: str | None) -> T:
    if text is None:
        raise LLMError(f"No text in the response (stop_reason={stop_reason}).", usage=spent)
    try:
        return schema.model_validate_json(text)
    except ValidationError as error:
        raise LLMError(f"The model returned output that does not match the schema ({error.error_count()} errors).",
                       usage=spent) from error


def _detail(error: anthropic.APIStatusError) -> str:
    """The API's own error message (never contains the key), shortened for storage."""
    body = error.body if isinstance(error.body, dict) else {}
    message = (body.get("error") or {}).get("message") or error.message or ""
    return message[:MAX_ERROR_DETAIL]


def _model_of(block, side: str) -> str | None:
    """Model id from a fallback block's `from`/`to` (typed on the beta endpoint, a dict if parsed loosely)."""
    info = getattr(block, "from_" if side == "from" else side, None)
    if info is None and isinstance(block, dict):
        info = block.get(side)
    return getattr(info, "model", None) or (info.get("model") if isinstance(info, dict) else None)
