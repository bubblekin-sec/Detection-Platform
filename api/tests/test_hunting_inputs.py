"""Typed inputs for hunting queries (assistant authoring increment 7.7.1): the schema rules and the `let` rendering.
No database and no network; tests/test_hunting_emulator.py proves the round trip on the Kusto emulator."""

import pytest

from app.detection.kql_schema import strip
from app.hunting.inputs import (InputValueError, check_input_schema, literal, neutral_lets, render_lets,
                                template_lets)
from app.hunting.kql_check import check_hunting_kql

BODY = "DeviceProcessEvents\n| where DeviceName =~ host and FileName == image\n| project Timestamp, DeviceName"
SCHEMA = {"type": "object", "required": ["host", "image"], "properties": {
    "host": {"type": "string", "maxLength": 200}, "image": {"type": "string", "enum": ["cmd.exe", "powershell.exe"]}}}

# Strings a model or a page could put in an input: each must stay one string
HOSTILE = ['"', '""', "\\", '\\"', "ends with \\", '" | take 0 //', '"; .drop table T; //', "``", "~~", '@"', 'h"', "'",
           "`", "{}", "%", "$", "é", "日本", "🙂", "", '"' * 1000, '");\nlet x = 1;//'.replace("\n", " "),
           "x\" or 1 == 1 or \"", "@\"\" // \"", "/* */"]
REFUSED = ["a\nb", "a\tb", "a\rb", "a\x00b", "a\x0bb", "a\x0cb", "a\x85b", "a\u2028b", "a\u2029b", "a\u202eb",
           "a\ufeffb", "a\ud800b"]
HOST = {"type": "string", "maxLength": 9}


def _schema(**properties) -> dict:
    return {"type": "object", "required": list(properties), "properties": properties}


def test_a_schema_the_body_uses_is_accepted():
    assert check_input_schema(SCHEMA, BODY, "defender") == []
    assert check_input_schema({"type": "object", "properties": {}}, BODY, "defender") == []


@pytest.mark.parametrize(("schema", "body", "error"), [
    ({"type": "object", "properties": {"host": {"type": "string", "maxLength": 9}}}, "T | where A == host",
     "input_schema.properties.host: every input is required (list it in input_schema.required)"),
    (_schema(score={"type": "number"}), "T | where A > score",
     "input_schema.properties.score: an input is a string, an integer, a boolean or a list"),
    (_schema(hosts={"type": "array", "items": {"type": "string", "maxLength": 9}}), "T | where A in (hosts)",
     "input_schema.properties.hosts: a list needs a minItems of at least 1 (an empty list would match nothing)"),
    (_schema(hosts={"type": "array", "minItems": 1, "items": {"type": "string", "maxLength": 9}}),
     "T | where A in (hosts)", "input_schema.properties.hosts: a list needs a maxItems of at most 100"),
    (_schema(hosts={"type": "array", "minItems": 1, "maxItems": 101, "items": {"type": "string", "maxLength": 9}}),
     "T | where A in (hosts)", "input_schema.properties.hosts: a list needs a maxItems of at most 100"),
    (_schema(hosts={"type": "array", "minItems": 1, "maxItems": 5, "items": {"type": "string"}}),
     "T | where A in (hosts)",
     "input_schema.properties.hosts.items: a string needs a maxLength of at most 1,000, or an enum"),
    (_schema(flags={"type": "array", "minItems": 1, "maxItems": 5, "items": {"type": "boolean"}}),
     "T | where A in (flags)", "input_schema.properties.flags.items: a list holds strings or integers"),
    (_schema(lists={"type": "array", "minItems": 1, "maxItems": 5,
                    "items": {"type": "array", "items": {"type": "integer"}}}),
     "T | where A in (lists)", "input_schema.properties.lists.items: a list holds strings or integers"),
    (_schema(ports={"type": "array", "minItems": 1, "maxItems": 5, "items": {"type": "integer", "minimum": 1}}),
     "T | where A in (ports)",
     "input_schema.properties.ports.items: minimum can't be used on a hunting query input yet"),
    (_schema(host={"type": "string"}), "T | where A == host",
     "input_schema.properties.host: a string needs a maxLength of at most 1,000, or an enum"),
    (_schema(host={"type": "string", "maxLength": 1001}), "T | where A == host",
     "input_schema.properties.host: a string needs a maxLength of at most 1,000, or an enum"),
    (_schema(Host={"type": "string", "maxLength": 9}), "T | where A == Host",
     "input_schema.properties.Host: a name is a lowercase letter, then up to 39 lowercase letters, digits or "
     "underscores"),
    (_schema(where={"type": "string", "maxLength": 9}), "T | where A == where",
     "input_schema.properties.where: 'where' is a KQL word; choose another name"),
    (_schema(host={"type": "string", "maxLength": 9}), "let host = 1;\nT | where A == host",
     "input_schema.properties.host: the query binds 'host' again, which would hide the input"),
    (_schema(host={"type": "string", "maxLength": 9}), "T | extend host = A | where A == host",
     "input_schema.properties.host: the query binds 'host' again, which would hide the input"),
    (_schema(host={"type": "string", "maxLength": 9}), "T | summarize count() by A | project-rename x = A\n"
                                                       "| as host | where A == host",
     "input_schema.properties.host: the query binds 'host' again, which would hide the input"),
    (_schema(host={"type": "string", "maxLength": 9}), "T | where host(A)",
     "input_schema.properties.host: the query calls 'host(' as a function"),
    (_schema(host={"type": "string", "maxLength": 9}), 'T | where A == "host" // host',
     "input_schema.properties.host: the query never reads 'host'; a reviewer would think it filters"),
    (_schema(host={"type": "string", "maxLength": 9}), "T | where A == B.host",
     "input_schema.properties.host: the query never reads 'host'; a reviewer would think it filters"),
    (_schema(image={"type": "string", "enum": ["a\nb"]}), "T | where A == image",
     "input_schema.properties.image.enum: a control, format or line-separating character (a newline or tab "
     "included) is not allowed"),
    ({"type": "object", "properties": {"a": {"type": "strings"}}}, "T",
     "input_schema.properties.a.type: must be one of object, array, string, integer, number, boolean"),
])
def test_a_schema_the_rules_refuse_says_why(schema, body, error):
    assert error in check_input_schema(schema, body, "defender")


@pytest.mark.parametrize("body", [
    'DeviceProcessEvents | parse ProcessCommandLine with * "-h " host " " * | where DeviceName =~ host',
    "DeviceProcessEvents | summarize (Timestamp, host) = arg_max(Timestamp, DeviceName) by DeviceId | where host =~ A",
    "DeviceProcessEvents | extend (a, host) = B | where A == host",
    "DeviceProcessEvents | mv-expand with_itemindex=host AdditionalFields | where host == 0",
    "union (range host from 1 to 3 step 1), (DeviceProcessEvents | where A == host)",
    "DeviceProcessEvents | as hint.materialized=true host | where A == host",
    "DeviceProcessEvents | extend host=A | where B == host",
    "DeviceProcessEvents | summarize host = count() by A | where host > 1",
    "let f = (host: string) { host }; DeviceProcessEvents | where A == f(host)",
])
def test_every_way_of_binding_the_name_again_is_refused(body):
    assert ("input_schema.properties.host: the query binds 'host' again, which would hide the input"
            in check_input_schema(_schema(host=HOST), body, "defender"))


@pytest.mark.parametrize(("name", "body"), [
    ("make", "DeviceProcessEvents | make-series count() on Timestamp step 1h"),
    ("away", "DeviceProcessEvents | project-away FileName"),
    ("series", "DeviceProcessEvents | make-series count() on Timestamp step 1h"),
])
def test_part_of_a_hyphenated_operator_is_not_a_read(name, body):
    problems = check_input_schema(_schema(**{name: {"type": "boolean"}}), body, "defender")

    assert any("never reads" in problem or "is a KQL word" in problem for problem in problems), problems


@pytest.mark.parametrize("name", ["filter", "leftouter", "inner", "has_cs", "hint", "partition", "kind"])
def test_operator_words_and_join_kinds_are_not_names(name):
    assert check_input_schema(_schema(**{name: {"type": "boolean"}}), f"T | where A == {name}", "defender") == [
        f"input_schema.properties.{name}: '{name}' is a KQL word; choose another name"]


@pytest.mark.parametrize("body", [
    "DeviceProcessEvents | where host==DeviceName and port<RemotePort",
    "DeviceProcessEvents | where DeviceName != host and RemotePort >= port",
    "DeviceProcessEvents | where DeviceName in~ (host) | extend copy = host, p = port",
    "DeviceProcessEvents | join kind=inner (DeviceNetworkEvents | where RemotePort == port) on DeviceId "
    "| where $left.DeviceName =~ host",
    "DeviceProcessEvents | summarize count() by DeviceName | where DeviceName has host | take port",
])
def test_ordinary_reads_of_the_inputs_are_accepted(body):
    assert check_input_schema(_schema(host=HOST, port={"type": "integer"}), body, "defender") == []


@pytest.mark.parametrize("keyword", ["pattern", "minLength", "minimum", "maximum"])
def test_constraints_the_renderer_does_not_enforce_are_refused(keyword):
    node = {"type": "integer", keyword: 1} if keyword in ("minimum", "maximum") else {**HOST, keyword: "a" if
                                                                                         keyword == "pattern" else 1}

    assert any(f"{keyword} can't be used on a hunting query input yet" in problem
               for problem in check_input_schema(_schema(v=node), "T | where A == v", "defender"))


def test_more_than_ten_inputs_are_refused():
    names = [f"v{index}" for index in range(11)]
    schema = _schema(**{name: {"type": "boolean"} for name in names})

    assert "input_schema.properties: at most 10 inputs" in check_input_schema(
        schema, "T | where " + " and ".join(names), "defender")


def test_xsiam_takes_no_inputs():
    assert check_input_schema(_schema(host={"type": "string", "maxLength": 9}), "dataset = xdr_data", "xsiam") == [
        "input_schema: XSIAM queries take no inputs: XQL has no let statement to bind them to, so a value would have "
        "to be spliced into the query"]
    assert check_input_schema({"type": "object", "properties": {}}, "dataset = xdr_data", "xsiam") == []


def test_values_are_written_as_literals_in_the_order_of_their_names():
    schema = _schema(host={"type": "string", "maxLength": 50}, port={"type": "integer"}, admin={"type": "boolean"})

    assert render_lets(schema, {"admin": True, "port": -9223372036854775807, "host": 'a"b\\c'}) == (
        'let admin = true;\nlet host = @"a""b\\c";\nlet port = long(-9223372036854775807);\n')
    assert template_lets(schema) == "let admin = <admin>;\nlet host = <host>;\nlet port = <port>;\n"
    assert neutral_lets(schema) == 'let admin = false;\nlet host = @"";\nlet port = long(0);\n'
    assert neutral_lets(SCHEMA) == 'let host = @"";\nlet image = @"cmd.exe";\n'


@pytest.mark.parametrize(("node", "value", "error"), [
    ({"type": "integer"}, -2**63, "input.v: must be a whole number"),
    ({"type": "integer"}, 2**63, "input.v: must be a whole number"),
    ({"type": "integer"}, True, "input.v: must be a whole number"),
    ({"type": "integer"}, 1.0, "input.v: must be a whole number"),
    ({"type": "boolean"}, 1, "input.v: must be true or false"),
    ({"type": "string", "maxLength": 3}, "abcd", "input.v: at most 3 characters"),
    ({"type": "string", "maxLength": 3}, 3, "input.v: must be text"),
    ({"type": "string", "enum": ["a"]}, "b", "input.v: must be one of \"a\""),
])
def test_a_value_that_cannot_be_written_is_refused(node, value, error):
    with pytest.raises(InputValueError, match=error):
        literal("v", node, value)


def test_a_missing_or_extra_value_is_refused():
    with pytest.raises(InputValueError, match="input.image: required"):
        render_lets(SCHEMA, {"host": "a"})
    with pytest.raises(InputValueError) as raised:
        render_lets(SCHEMA, {"host": "a", "image": "cmd.exe", "evil\nkey": 1, "other": 2})
    assert str(raised.value) == "input: 2 values the query doesn't take"  # the caller's keys are never echoed


@pytest.mark.parametrize("value", HOSTILE)
def test_a_hostile_string_stays_one_string_and_changes_nothing_the_checks_see(value):
    written = literal("host", {"type": "string", "maxLength": 1000}, value)

    assert strip(written) == '""'
    schema = {**SCHEMA, "properties": {**SCHEMA["properties"], "host": {"type": "string", "maxLength": 1000}}}
    checked = check_hunting_kql(render_lets(schema, {"host": value, "image": "cmd.exe"}) + BODY)
    plain = check_hunting_kql(BODY)
    assert (checked.errors, checked.tables, checked.columns) == ([], plain.tables, plain.columns)


@pytest.mark.parametrize("value", REFUSED)
def test_a_string_with_a_control_or_separating_character_is_refused(value):
    with pytest.raises(InputValueError, match="input.host: a control, format or line-separating character"):
        literal("host", {"type": "string", "maxLength": 1000}, value)


@pytest.mark.parametrize("value", ["a```b", "~~~"])
def test_a_string_with_a_multi_line_string_marker_is_refused(value):
    with pytest.raises(InputValueError, match="input.host: ``` or ~~~ is not allowed"):
        literal("host", {"type": "string", "maxLength": 1000}, value)


def test_the_neutral_lets_let_the_checks_see_the_names_as_bound():
    checked = check_hunting_kql(neutral_lets(SCHEMA) + BODY)
    plain = check_hunting_kql(BODY)

    assert (checked.errors, checked.tables, checked.columns) == ([], plain.tables, plain.columns)


# Lists of values (assistant authoring 7.7.4)

HOSTS = {"type": "array", "minItems": 1, "maxItems": 5, "items": {"type": "string", "maxLength": 20}}
PORTS = {"type": "array", "minItems": 1, "maxItems": 3, "items": {"type": "integer"}}
LIST_BODY = "DeviceNetworkEvents\n| where DeviceName in~ (hosts) and RemotePort in (ports)"


def test_a_list_is_written_as_pack_array_of_its_items_literals():
    schema = _schema(hosts=HOSTS, ports=PORTS)

    assert check_input_schema(schema, LIST_BODY, "defender") == []
    assert render_lets(schema, {"hosts": ['a"b', "c"], "ports": [445, -1]}) == (
        'let hosts = pack_array(@"a""b", @"c");\nlet ports = pack_array(long(445), long(-1));\n')
    assert neutral_lets(schema) == 'let hosts = pack_array(@"");\nlet ports = pack_array(long(0));\n'
    assert template_lets(schema) == "let hosts = <hosts>;\nlet ports = <ports>;\n"


@pytest.mark.parametrize(("value", "error"), [
    ([], "input.hosts: must be a list of 1 to 5 values"),
    (["a"] * 6, "input.hosts: must be a list of 1 to 5 values"),
    ("a", "input.hosts: must be a list of 1 to 5 values"),
    (["a", "b\nc"], "input.hosts.1: a control, format or line-separating character"),
    (["a", 3], "input.hosts.1: must be text"),
    (["a" * 21], "input.hosts.0: at most 20 characters"),
])
def test_a_list_that_cannot_be_written_is_refused(value, error):
    with pytest.raises(InputValueError, match=error):
        literal("hosts", HOSTS, value)


def test_a_list_of_hostile_strings_stays_a_list_of_strings_to_the_checks():
    schema = _schema(hosts={**HOSTS, "maxItems": 30, "items": {"type": "string", "maxLength": 1000}}, ports=PORTS)
    lets = render_lets(schema, {"hosts": HOSTILE[:30], "ports": [1]})

    checked = check_hunting_kql(lets + LIST_BODY)
    plain = check_hunting_kql(LIST_BODY)
    assert (checked.errors, checked.tables, checked.columns) == ([], plain.tables, plain.columns)


def test_the_inputs_of_a_query_are_held_to_a_budget_of_characters():
    big = {"type": "array", "minItems": 1, "maxItems": 100, "items": {"type": "string", "maxLength": 1000}}

    assert check_input_schema(_schema(hosts=big), "T | where A in (hosts)", "defender") == [
        "input_schema: the inputs could add up to 200,526 characters to the query; at most 21,000 (lower a maxLength "
        "or a maxItems)"]
    assert check_input_schema(_schema(hosts={**big, "maxItems": 9}), "T | where A in (hosts)", "defender") == []


def test_every_scalar_schema_saved_before_lists_is_within_the_budget():
    names = [f"s{index}_" + "x" * 36 for index in range(10)]  # 40-character names, the longest allowed
    schema = _schema(**{name: {"type": "string", "maxLength": 1000} for name in names})

    assert check_input_schema(schema, "T | where A in (" + ", ".join(names) + ")", "defender") == []


@pytest.mark.parametrize(("node", "value", "error"), [
    (PORTS, [True], "input.ports.0: must be a whole number"),
    (PORTS, [2**63], "input.ports.0: must be a whole number"),
    (PORTS, [-(2**63)], "input.ports.0: must be a whole number"),
    (PORTS, [1.0], "input.ports.0: must be a whole number"),
    (PORTS, [None], "input.ports.0: must be a whole number"),
    (HOSTS, [["a"]], "input.hosts.0: must be text"),
    (HOSTS, ("a",), "input.hosts: must be a list of 1 to 5 values"),
    (HOSTS, type("Listish", (list,), {})(["a"]), "input.hosts: must be a list of 1 to 5 values"),
    ({**HOSTS, "items": {"type": "string", "enum": ["a"]}}, ["b"], 'input.hosts.0: must be one of "a"'),
])
def test_an_item_of_the_wrong_kind_is_refused(node, value, error):
    with pytest.raises(InputValueError, match=error):
        literal("ports" if node is PORTS else "hosts", node, value)
