"""Provider-neutral LLM interface. Pipeline stages depend only on this module."""

from dataclasses import dataclass
from typing import Any, Literal, Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)
Effort = Literal["low", "medium", "high", "xhigh", "max"]


class LLMError(Exception):
    """A call failed. The message is safe to store and show (never contains credentials)."""

    def __init__(
        self, message: str, *, retryable: bool = False, systemic: bool = False, usage: "LLMUsage | None" = None
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        # True when every further call would fail the same way (credentials, model access, rate limit, outage),
        # as opposed to a problem with this one response (token limit, malformed output).
        self.systemic = systemic
        # Tokens billed for a response that was returned but unusable (refusal, token limit, wrong shape); else None.
        self.usage = usage


class LLMRefusal(LLMError):
    """The model declined the request (for example a safety classifier on malware content)."""


@dataclass(frozen=True)
class LLMUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0


@dataclass(frozen=True)
class LLMResult[T: BaseModel]:
    output: T
    model: str
    usage: LLMUsage
    request_id: str | None = None
    fallback_from: str | None = None  # the requested model, when a fallback model served the response


@dataclass(frozen=True)
class LLMTool:
    name: str
    description: str
    input_schema: dict[str, Any]  # JSON Schema of the arguments


@dataclass(frozen=True)
class LLMToolCall:
    id: str
    name: str
    arguments: dict[str, Any] | None  # None when the model's arguments were not a JSON object


@dataclass(frozen=True)
class LLMToolResult:
    call_id: str
    content: str
    is_error: bool = False


@dataclass(frozen=True)
class LLMToolTurn[T: BaseModel]:
    """One reply in a tool-calling conversation: tool calls, or the answer validated into the schema asked for.
    `native` is the provider's own form of the reply, sent back unchanged in the next request."""

    calls: tuple[LLMToolCall, ...]
    answer: T | None
    model: str
    usage: LLMUsage
    native: Any = None
    request_id: str | None = None


# After the first user message: each reply, then the results of the tools it called.
LLMHistory = list[LLMToolTurn | tuple[LLMToolResult, ...]]


class LLMClient(Protocol):
    provider: str

    def complete_json(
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
        """One request; returns `schema` validated from the model's structured output, or raises LLMError.

        `fallbacks`: let the provider retry a safety refusal on a fallback model, where it supports that.
        """
        ...

    def complete_with_tools(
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
        """One turn of a tool-calling loop the caller runs: the model calls at most one of `tools`, or answers with
        output matching `schema` (tool choice "auto"). With `final` it may not call tools. Raises LLMError (with the
        usage billed) for a refusal, the token limit, or an answer that does not match `schema`."""
        ...
