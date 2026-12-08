from pathlib import Path

from app.sources.fetch import FetchError, FetchResult

FEED_FIXTURES = Path(__file__).parent / "fixtures" / "feeds"


def fixture_bytes(name: str) -> bytes:
    return (FEED_FIXTURES / name).read_bytes()


class FakeFetcher:
    """Serves canned responses by exact URL and records every URL requested."""

    def __init__(self, routes: dict[str, FetchResult | FetchError] | None = None) -> None:
        self.routes = routes or {}
        self.requested: list[str] = []

    def serve(self, url: str, body: bytes, *, status: int = 200, content_type: str = "application/rss+xml") -> None:
        self.routes[url] = FetchResult(url=url, status=status, content_type=content_type, body=body)

    def fail(self, url: str, error: FetchError) -> None:
        self.routes[url] = error

    def fetch(self, url: str, *, max_bytes: int | None = None) -> FetchResult:
        self.requested.append(url)
        result = self.routes.get(url)
        if result is None:
            raise FetchError(f"FakeFetcher has no route for {url}")
        if isinstance(result, FetchError):
            raise result
        return result


class ScriptedLLM:
    """Returns queued outputs (or raises queued errors) per schema; records every call for assertions."""

    provider = "scripted"

    def __init__(self) -> None:
        self.queued: dict[str, list] = {}
        self.defaults: dict[str, object] = {}
        self.calls: list[dict] = []
        self.tool_turns: list = []  # replies to complete_with_tools, in order

    def queue_tool_turns(self, *turns) -> None:
        """Each turn: a list of (tool name, arguments) the model calls, a dict answer, an exception to raise, or a
        function returning one of those when the turn comes (for arguments known only then, such as a draft's id)."""
        self.tool_turns.extend(turns)

    def complete_with_tools(self, *, model, system, user, history, tools, schema, final=False, effort=None,
                            max_tokens=16000):
        from app.llm.client import LLMToolCall, LLMToolTurn, LLMUsage

        self.calls.append({"model": model, "system": system, "user": user, "schema": schema.__name__,
                           "tools": [tool.name for tool in tools], "final": final, "history": len(history)})
        if not self.tool_turns:
            raise AssertionError("ScriptedLLM has no queued tool turn")
        reply = self.tool_turns.pop(0)
        if callable(reply) and not isinstance(reply, BaseException):
            reply = reply()
        if isinstance(reply, BaseException):
            raise reply
        usage = LLMUsage(input_tokens=1000, output_tokens=100, cache_read_tokens=0)
        if isinstance(reply, list):
            calls = tuple(LLMToolCall(f"call_{len(self.calls)}_{i}", name, args) for i, (name, args) in enumerate(reply))
            return LLMToolTurn(calls=calls, answer=None, model=model, usage=usage, native={"turn": len(self.calls)})
        return LLMToolTurn(calls=(), answer=schema.model_validate(reply), model=model, usage=usage)

    def default(self, schema: type | str, output) -> None:
        """Output returned whenever nothing is queued for this schema."""
        self.defaults[schema if isinstance(schema, str) else schema.__name__] = output

    def queue(self, schema: type | str, *outputs) -> None:
        name = schema if isinstance(schema, str) else schema.__name__
        self.queued.setdefault(name, []).extend(outputs)

    def complete_json(self, *, model, system, user, schema, effort=None, max_tokens=16000, fallbacks=False):
        from app.llm.client import LLMResult, LLMUsage

        self.calls.append(
            {"model": model, "system": system, "user": user, "schema": schema.__name__, "effort": effort, "fallbacks": fallbacks}
        )
        pending = self.queued.get(schema.__name__) or []
        if not pending and schema.__name__ in self.defaults:
            pending = [self.defaults[schema.__name__]]
        if not pending:
            raise AssertionError(f"ScriptedLLM has no queued output for {schema.__name__}")
        output = pending.pop(0)
        if callable(output) and not isinstance(output, type):
            output = output()  # a callback can probe state mid-call (locks, run status) and return the output
        if isinstance(output, BaseException):
            raise output
        if isinstance(output, LLMResult):  # a full result scripts the served model, e.g. a fallback
            return output
        if isinstance(output, dict):  # dynamic schemas (extraction) are queued as plain data
            output = schema.model_validate(output)
        usage = LLMUsage(input_tokens=1200, output_tokens=150, cache_read_tokens=0)
        return LLMResult(output=output, model=model, usage=usage, request_id="req_test")


class FakeHuntingClient:
    """Stands in for a security platform: returns one result (or raises one error) and records what it was sent."""

    def __init__(self, outcome):
        self.outcome = outcome
        self.calls: list[dict] = []

    def run(self, query, *, lookback_hours, timeout_seconds):
        self.calls.append({"query": query, "lookback_hours": lookback_hours, "timeout_seconds": timeout_seconds})
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome

    def list_alerts(self, *, created_after, statuses=(), severities=(), top, timeout_seconds):
        self.calls.append({"alerts_after": created_after, "statuses": list(statuses), "severities": list(severities),
                           "top": top, "timeout_seconds": timeout_seconds})
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome

    def list_detection_rules(self, *, top, timeout_seconds):
        self.calls.append({"rules_top": top, "timeout_seconds": timeout_seconds})
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome
