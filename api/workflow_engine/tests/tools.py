"""Trivial tools, a scripted model and sample definitions for the engine's tests."""

from pydantic import BaseModel

from workflow_engine.ports import AgentTurn, ModelError, ModelResult, ToolCall
from workflow_engine.registry import ToolContext, ToolError, ToolRegistry


class FakeModel:
    """Returns queued replies (dicts validated into the requested schema, or ModelErrors) and records every call."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls: list[dict] = []

    def complete_json(self, *, tier, system, user, schema, max_tokens):
        self.calls.append({"tier": tier, "system": system, "user": user, "schema": schema, "max_tokens": max_tokens})
        reply = self.replies.pop(0)
        if isinstance(reply, ModelError):
            raise reply
        return ModelResult(output=schema.model_validate(reply), model=f"fake-{tier}", input_tokens=100, output_tokens=50)

    def call_tools(self, *, tier, system, user, history, tools, schema, final, max_tokens):
        """Replies are `calls(...)` for tool calls, a dict for the answer, or a ModelError."""
        self.calls.append({"tier": tier, "system": system, "user": user, "history": list(history),
                           "tools": [tool.name for tool in tools], "final": final, "max_tokens": max_tokens})
        reply = self.replies.pop(0)
        if isinstance(reply, ModelError):
            raise reply
        if isinstance(reply, tuple):
            return AgentTurn(calls=reply, answer=None, model=f"fake-{tier}", input_tokens=100, output_tokens=50)
        return AgentTurn(calls=(), answer=schema.model_validate(reply), model=f"fake-{tier}", input_tokens=100,
                         output_tokens=50)


def calls(*requested: tuple[str, dict | None]) -> tuple[ToolCall, ...]:
    """A scripted reply that calls tools: calls(("shout", {"name": "ann"}))."""
    return tuple(ToolCall(id=f"call-{index}", name=name, arguments=arguments)
                 for index, (name, arguments) in enumerate(requested))


BEHAVIOURS_SKILL = {
    "slug": "find-behaviours", "name": "Find behaviours", "instructions": "List the behaviours.",
    "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
    "output_schema": {"type": "object", "required": ["behaviours"], "properties": {"behaviours": {
        "type": "array", "items": {"type": "object", "required": ["summary", "quote", "techniques"], "properties": {
            "summary": {"type": "string"}, "quote": {"type": "string"},
            "techniques": {"type": "array", "items": {"type": "string"}},
        }}}}},
    "model_tier": "fast",
    "limits": {"max_output_tokens": 500},
}


# A skill that calls tools (an agent step's skill): shout and greet may be called, counter may not (not for agents).
AGENT_SKILL = {
    "slug": "loud-greeter", "name": "Loud greeter", "instructions": "Greet the person loudly, using the tools.",
    "input_schema": {"type": "object", "properties": {"who": {"type": "string"}}, "required": ["who"]},
    "output_schema": {"type": "object", "required": ["greeting"], "properties": {"greeting": {"type": "string"}}},
    "model_tier": "strong",
    "allowed_tools": ["shout", "greet"],
    "limits": {"max_output_tokens": 300, "max_turns": 4, "max_step_tokens": 5000},
}


class Name(BaseModel):
    name: str


class Text(BaseModel):
    text: str


class Words(BaseModel):
    words: int


class Tokens(BaseModel):
    tokens: int


class Nothing(BaseModel):
    pass


class Count(BaseModel):
    count: int
    labels: list[str] = []
    note: str | None = None


def make_registry(calls: list[str] | None = None, fail: set[str] | None = None) -> ToolRegistry:
    """`fail`: names the `shout` tool fails on; change the set between runs to make a re-run succeed."""
    calls = calls if calls is not None else []
    fail = fail if fail is not None else set()
    registry = ToolRegistry()

    @registry.tool(name="shout", description="Upper-cases a name; fails on the names in `fail`.", input_model=Name,
                   output_model=Text, for_agents=True)
    def shout(given: Name, context: ToolContext) -> Text:
        calls.append(f"shout:{given.name}")
        if given.name in fail:
            raise ToolError(f"cannot shout {given.name}")
        context.record_tokens(10)
        return Text(text=given.name.upper())

    @registry.tool(name="greet", description="Greets someone.", input_model=Name, output_model=Text, for_agents=True)
    def greet(given: Name, context: ToolContext) -> Text:
        calls.append(f"greet:{given.name}")
        return Text(text=f"hello {given.name}")

    @registry.tool(name="count_words", description="Counts words.", input_model=Text, output_model=Words, for_agents=True)
    def count_words(given: Text, context: ToolContext) -> Words:
        calls.append("count_words")
        return Words(words=len(given.text.split()))

    @registry.tool(name="spend", description="Pretends to call a model.", input_model=Tokens, output_model=Nothing)
    def spend(given: Tokens, context: ToolContext) -> Nothing:
        calls.append("spend")
        context.record_tokens(given.tokens)
        return Nothing()

    @registry.tool(name="refuse", description="Fails with a message.", input_model=Nothing, output_model=Nothing, for_agents=True)
    def refuse(given: Nothing, context: ToolContext) -> Nothing:
        raise ToolError("Article 7 not found.")

    @registry.tool(name="explode", description="Has a bug.", input_model=Nothing, output_model=Nothing, for_agents=True)
    def explode(given: Nothing, context: ToolContext) -> Nothing:
        raise RuntimeError("secret connection string")

    @registry.tool(name="counter", description="Returns a structured count.", input_model=Nothing, output_model=Count)
    def counter(given: Nothing, context: ToolContext) -> Count:
        return Count(count=2, labels=["a", "b"])

    return registry


def workflow(*steps: dict, inputs: list[dict] | None = None, token_budget: int = 1000) -> dict:
    return {
        "slug": "greeting", "name": "Greeting", "inputs": inputs if inputs is not None else [{"name": "who", "type": "string"}],
        "limits": {"token_budget": token_budget}, "steps": list(steps),
    }


def make_serving_registry(calls: list[str] | None = None) -> ToolRegistry:
    """make_registry's tools plus `served_count`, which is not in `_tools`: served by overriding `get` and iteration,
    as a host serving tools from its database does (PORTING.md, step 3). The engine must find it all the same."""
    from workflow_engine.registry import Tool

    log = calls if calls is not None else []

    def count(given: Text, context: ToolContext) -> Words:
        log.append("served_count")
        return Words(words=len(given.text.split()))

    served = Tool(name="served_count", description="Counts words; served, not registered.", input_model=Text,
                  output_model=Words, run=count, for_agents=True)
    base = make_registry(calls)

    class ServingRegistry(ToolRegistry):
        def get(self, name):
            return served if name == "served_count" else super().get(name)

        def __iter__(self):
            return iter(sorted([*super().__iter__(), served], key=lambda tool: tool.name))

    registry = ServingRegistry()
    registry._tools.update(base._tools)
    assert "served_count" not in registry._tools
    return registry
