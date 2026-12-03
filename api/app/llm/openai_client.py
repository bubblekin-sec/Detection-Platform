"""OpenAI-compatible provider (official `openai` SDK, Chat Completions), for an Azure AI Foundry deployment or any
endpoint that speaks the OpenAI v1 API.

Chat Completions rather than Responses: Foundry's v1 endpoint and OpenAI-compatible gateways implement it. The cost
is that a reasoning model's hidden reasoning is not carried between tool-calling turns.

Structured output uses a strict `json_schema` response format; the reply is still validated here against the pydantic
model, which stays authoritative. As in the Anthropic client, the finish reason is checked before the text is parsed.
`model` is the deployment name on Foundry. There is no server-side fallback on a refusal (`fallbacks` is ignored).
"""

import json
from typing import Any

import httpx2
import openai
from openai.lib._pydantic import to_strict_json_schema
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
# Chat Completions takes low/medium/high; the higher levels some settings allow map to high.
_REASONING_EFFORT = {"low": "low", "medium": "medium", "high": "high", "xhigh": "high", "max": "high"}


class OpenAILLMClient:
    provider = "openai"

    def __init__(
        self, *, api_key: str, base_url: str, timeout_seconds: float, reasoning_effort: bool = True,
        max_retries: int = 2, http_client: httpx2.Client | None = None,
    ) -> None:
        # The SDK retries connection errors, 408/409/429 and 5xx with backoff (max_retries).
        self._client = openai.OpenAI(api_key=api_key, base_url=base_url, timeout=timeout_seconds,
                                     max_retries=max_retries, http_client=http_client)
        self._reasoning_effort = reasoning_effort  # some deployments reject the parameter: OPENAI_REASONING_EFFORT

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
        request = self._request(model, [{"role": "system", "content": system}, {"role": "user", "content": user}],
                                schema, effort, max_tokens)
        response = self._send(model, request)
        spent, message = _check(response, max_tokens)
        parsed = _parse(message.content, schema, spent)
        return LLMResult(output=parsed, model=response.model, usage=spent, request_id=_request_id(response))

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
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        for item in history:
            if isinstance(item, LLMToolTurn):
                messages.append(item.native)
            else:  # no is_error field in this API: say so in the content
                messages += [{"role": "tool", "tool_call_id": result.call_id,
                              "content": ("Error: " if result.is_error else "") + result.content} for result in item]
        request = self._request(model, messages, schema, effort, max_tokens)
        if tools:
            request["tools"] = [{"type": "function", "function": {
                "name": tool.name, "description": tool.description, "parameters": tool.input_schema}} for tool in tools]
            # Forced tool choice isn't needed: "none" keeps the turn limit on the last turn, as with Anthropic.
            request["tool_choice"] = "none" if final else "auto"
            request["parallel_tool_calls"] = False
        response = self._send(model, request)
        spent, message = _check(response, max_tokens)
        calls = tuple(LLMToolCall(id=call.id, name=call.function.name, arguments=_arguments(call.function.arguments))
                      for call in message.tool_calls or [] if call.type == "function")
        native = {"role": "assistant", "content": message.content}
        if calls:
            if final:
                raise LLMError("The model called a tool on its last turn, where it had to answer.", usage=spent)
            native["tool_calls"] = [{"id": call.id, "type": "function", "function": {
                "name": call.function.name, "arguments": call.function.arguments}}
                for call in message.tool_calls if call.type == "function"]
            return LLMToolTurn(calls=calls, answer=None, model=response.model, usage=spent, native=native,
                               request_id=_request_id(response))
        return LLMToolTurn(calls=(), answer=_parse(message.content, schema, spent), model=response.model, usage=spent,
                           native=native, request_id=_request_id(response))

    def _request(self, model: str, messages: list[dict[str, Any]], schema: type[BaseModel], effort: Effort | None,
                 max_tokens: int) -> dict[str, Any]:
        request: dict[str, Any] = {
            "model": model,
            "messages": messages,
            # max_completion_tokens, not max_tokens: reasoning models reject the latter. It includes reasoning tokens.
            "max_completion_tokens": max_tokens,
            "response_format": {"type": "json_schema", "json_schema": {
                "name": schema.__name__[:64], "schema": to_strict_json_schema(schema), "strict": True}},
        }
        if effort and self._reasoning_effort:
            request["reasoning_effort"] = _REASONING_EFFORT[effort]
        return request

    def _send(self, model: str, request: dict[str, Any]):
        """Make the request, turning SDK errors into LLMError with secret-free messages."""
        try:
            return self._client.chat.completions.create(**request)
        except openai.AuthenticationError as error:
            raise LLMError("The OpenAI-compatible endpoint rejected the API key (401). Check OPENAI_API_KEY in "
                           "api/.env.", systemic=True) from error
        except openai.PermissionDeniedError as error:
            raise LLMError(f"The API key is not allowed to use {model} (403): {_detail(error)}", systemic=True) from error
        except openai.NotFoundError as error:
            raise LLMError(f"Model or deployment {model} was not found (404). Check the model setting and "
                           "OPENAI_BASE_URL.", systemic=True) from error
        except openai.RateLimitError as error:
            raise LLMError("Rate limited by the OpenAI-compatible endpoint (429) after retries.", retryable=True,
                           systemic=True) from error
        except (openai.APITimeoutError, openai.APIConnectionError) as error:
            raise LLMError(f"Could not reach the OpenAI-compatible endpoint: {type(error).__name__}.", retryable=True,
                           systemic=True) from error
        except openai.BadRequestError as error:
            code = _code(error)
            if code == "content_filter":  # Azure content filtering, e.g. on malware text in an article
                raise LLMRefusal(f"The endpoint's content filter blocked this request: {_detail(error)}") from error
            if code == "context_length_exceeded":
                raise LLMError(f"The request is too long for {model}: {_detail(error)}") from error
            # Anything else (an unsupported parameter, a schema the endpoint can't take) fails every call alike.
            raise LLMError(f"OpenAI-compatible endpoint error 400: {_detail(error)}", systemic=True) from error
        except openai.APIStatusError as error:
            retryable = error.status_code >= 500
            raise LLMError(f"OpenAI-compatible endpoint error {error.status_code}: {_detail(error)}",
                           retryable=retryable, systemic=True) from error
        except openai.APIError as error:  # e.g. APIResponseValidationError
            raise LLMError(f"Unexpected response from the OpenAI-compatible endpoint ({type(error).__name__}).") from error


def _check(response, max_tokens: int):
    """The usage and the message, unless the reply was refused, filtered or cut off."""
    usage = response.usage
    cached = usage.prompt_tokens_details.cached_tokens if usage and usage.prompt_tokens_details else 0
    spent = LLMUsage(input_tokens=usage.prompt_tokens if usage else 0,
                     output_tokens=usage.completion_tokens if usage else 0, cache_read_tokens=cached or 0)
    if not response.choices:
        raise LLMError("The endpoint returned no choices.", usage=spent)
    choice = response.choices[0]
    if choice.message.refusal:
        raise LLMRefusal(f"The model declined this request: {choice.message.refusal[:MAX_ERROR_DETAIL]}", usage=spent)
    if choice.finish_reason == "content_filter":
        raise LLMRefusal("The endpoint's content filter stopped the reply.", usage=spent)
    if choice.finish_reason == "length":
        raise LLMError(f"The response hit the {max_tokens}-token limit before finishing (reasoning tokens count "
                       "toward it).", usage=spent)
    return spent, choice.message


def _parse[T: BaseModel](text: str | None, schema: type[T], spent: LLMUsage) -> T:
    if not text:
        raise LLMError("No text in the response.", usage=spent)
    try:
        return schema.model_validate_json(text)
    except ValidationError as error:
        raise LLMError(f"The model returned output that does not match the schema ({error.error_count()} errors).",
                       usage=spent) from error


def _arguments(text: str) -> dict[str, Any] | None:
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _request_id(response) -> str | None:
    return getattr(response, "_request_id", None)


def _code(error: openai.APIStatusError) -> str | None:
    body = error.body if isinstance(error.body, dict) else {}
    inner = body.get("error") if isinstance(body.get("error"), dict) else body
    return getattr(error, "code", None) or inner.get("code")


def _detail(error: openai.APIStatusError) -> str:
    """The endpoint's own error message (never contains the key), shortened for storage."""
    body = error.body if isinstance(error.body, dict) else {}
    inner = body.get("error") if isinstance(body.get("error"), dict) else body
    return str(inner.get("message") or error.message or "")[:MAX_ERROR_DETAIL]
