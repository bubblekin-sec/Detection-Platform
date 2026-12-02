import pytest
from pydantic import ValidationError

from workflow_engine.schemas import check_schema, model_from_schema


def test_unsupported_keywords_and_shapes_are_named_by_path():
    schema = {"type": "object", "required": ["a", "missing"], "properties": {
        "a": {"type": "string", "format": "email", "pattern": "("},
        "b": {"type": "array"},
        "c": {"anyOf": [{"type": "string"}]},
        "d": {"type": "integer", "minimum": 5, "maximum": 1},
        "e": {"type": "object", "additionalProperties": True},
    }}

    assert check_schema(schema, "output_schema") == [
        "output_schema.required: must list names from properties",
        "output_schema.properties.a.format: not supported (supported for string: description, enum, maxLength, minLength, pattern, type)",
        "output_schema.properties.a.pattern: must be a regular expression without look-around or backreferences",
        "output_schema.properties.b.items: required",
        "output_schema.properties.c.type: must be one of object, array, string, integer, number, boolean",
        "output_schema.properties.d.minimum: must not exceed maximum",
        "output_schema.properties.e.additionalProperties: only false is supported",
    ]


def test_common_mistakes_get_field_errors_not_crashes():
    schema = {"type": "object", "required": [["a"]], "properties": {
        "a": {"type": ["string", "null"]},
        "b": {"type": "string", "pattern": "^(?!T0)T\\d{4}$"},
        "c": {"type": "string", "enum": ["x"], "maxLength": 3},
    }}

    assert check_schema(schema, "output_schema") == [
        "output_schema.required: must list names from properties",
        "output_schema.properties.a.type: must be one of object, array, string, integer, number, boolean "
        "(a list of types is not supported: leave the property out of required to make it optional)",
        "output_schema.properties.b.pattern: must be a regular expression without look-around or backreferences",
        "output_schema.properties.c.enum: can't be combined with pattern, minLength or maxLength",
    ]


def test_the_root_must_be_an_object():
    assert check_schema({"type": "string"}, "input_schema") == ['input_schema: must be a JSON Schema object with "type": "object"']


def test_the_model_accepts_exactly_what_the_schema_describes():
    model = model_from_schema({"type": "object", "required": ["schema", "items"], "properties": {
        "schema": {"type": "string", "enum": ["a", "b"]},
        "items": {"type": "array", "maxItems": 2, "items": {"type": "string", "pattern": "^T\\d{4}$"}},
        "note": {"type": "string"},
    }}, "Example")

    parsed = model.model_validate({"schema": "a", "items": ["T1059"]})
    assert parsed.model_dump(by_alias=True) == {"schema": "a", "items": ["T1059"], "note": None}
    with pytest.raises(ValidationError) as raised:
        model.model_validate({"schema": "c", "items": ["T1", "T2", "T3"], "extra": 1})
    assert {".".join(map(str, e["loc"])) for e in raised.value.errors()} == {"schema", "items", "extra"}
    with pytest.raises(ValidationError) as raised:
        model.model_validate({"schema": "a", "items": ["T1"]})
    assert [e["type"] for e in raised.value.errors()] == ["string_pattern_mismatch"]
