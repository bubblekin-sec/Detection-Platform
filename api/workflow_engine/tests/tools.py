"""Trivial tools for the engine's tests."""

from pydantic import BaseModel

from workflow_engine.registry import ToolContext, ToolError, ToolRegistry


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


def make_registry(calls: list[str] | None = None) -> ToolRegistry:
    calls = calls if calls is not None else []
    registry = ToolRegistry()

    @registry.tool(name="greet", description="Greets someone.", input_model=Name, output_model=Text)
    def greet(given: Name, context: ToolContext) -> Text:
        calls.append(f"greet:{given.name}")
        return Text(text=f"hello {given.name}")

    @registry.tool(name="count_words", description="Counts words.", input_model=Text, output_model=Words)
    def count_words(given: Text, context: ToolContext) -> Words:
        calls.append("count_words")
        return Words(words=len(given.text.split()))

    @registry.tool(name="spend", description="Pretends to call a model.", input_model=Tokens, output_model=Nothing)
    def spend(given: Tokens, context: ToolContext) -> Nothing:
        calls.append("spend")
        context.record_tokens(given.tokens)
        return Nothing()

    @registry.tool(name="refuse", description="Fails with a message.", input_model=Nothing, output_model=Nothing)
    def refuse(given: Nothing, context: ToolContext) -> Nothing:
        raise ToolError("Article 7 not found.")

    @registry.tool(name="explode", description="Has a bug.", input_model=Nothing, output_model=Nothing)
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
