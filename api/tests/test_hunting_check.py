"""Hunting query documents and the static KQL checks (assistant authoring increment 7.1). No database."""

from pathlib import Path

import pytest

from app.hunting.document import check_hunting_query
from app.hunting.kql_check import check_hunting_kql
from workflow_engine import Invalid

CORPUS = Path(__file__).parent / "fixtures" / "hunting"


def _corpus(folder: str, header: str) -> list:
    """Each query file with what its first line (`// tables: ...` or `// refused: ...`) expects."""
    cases = []
    for path in sorted((CORPUS / folder).glob("*.kql")):
        first, _, body = path.read_text(encoding="utf-8").partition("\n")
        assert first.startswith(f"// {header}: "), path.name
        cases.append(pytest.param(body, first.removeprefix(f"// {header}: ").strip(), id=path.stem))
    return cases


def _document(**changes) -> dict:
    return {
        "name": "alerts_by_severity",
        "description": "Alerts in the last day, counted by severity.",
        "platform": "defender",
        "query": "AlertInfo\n| summarize Alerts = count() by Severity",
        "lookback_hours": 24,
        **changes,
    }


def _errors(document: dict, **options) -> list[str]:
    with pytest.raises(Invalid) as raised:
        check_hunting_query(document, **options)
    return raised.value.errors


@pytest.mark.parametrize(("kql", "tables"), _corpus("accepted", "tables"))
def test_an_accepted_corpus_query_passes_and_names_its_tables(kql, tables):
    result = check_hunting_kql(kql)

    assert result.errors == []
    assert result.unknown_columns == []
    assert result.tables == tables.split(", ")


@pytest.mark.parametrize(("kql", "reason"), _corpus("refused", "refused"))
def test_a_refused_corpus_query_says_why(kql, reason):
    errors = check_hunting_kql(kql).errors

    assert any(reason in error for error in errors), errors


def test_the_corpus_covers_both_outcomes():
    assert len(_corpus("accepted", "tables")) >= 5
    assert len(_corpus("refused", "refused")) >= 15


def test_columns_read_are_listed_in_the_order_used():
    result = check_hunting_kql('AlertInfo\n| where Severity == "High"\n| project Timestamp, Title, Severity')

    assert result.columns == ["Severity", "Timestamp", "Title"]


def test_every_problem_is_reported_at_once():
    errors = check_hunting_kql('DeviceDnsEvents\n| evaluate bag_unpack(X)\n| join (cluster("c").database("d").T) on Y;').errors

    assert errors == [
        "end the query without a final ';' (the row cap is added after the last line)",
        "'evaluate' is not allowed: plugins can reach outside the tables a reviewer sees",
        "'cluster(' is not allowed: reaches another cluster, database or workspace",
        "'database(' is not allowed: reaches another cluster, database or workspace",
        "Unknown Defender XDR tables: DeviceDnsEvents.",
    ]


def test_a_lone_carriage_return_cannot_hide_code_in_a_comment():
    # Kusto ends a line comment at a bare CR; a viewer that doesn't would show the join as part of the comment.
    hidden = 'AlertInfo // triage note\r| join (cluster("x").database("y").T) on AlertId'

    assert check_hunting_kql(hidden).errors == [
        "a control or invisible character (U+000D) is not allowed: it can hide where a line or a comment ends"
    ]


@pytest.mark.parametrize("code_point", [0x85, 0x2028, 0x2029, 0x200B, 0x202E, 0x00, 0x0C])
def test_other_line_ends_and_invisible_characters_are_refused(code_point):
    errors = check_hunting_kql(f"AlertInfo // note{chr(code_point)}.show tables").errors

    assert len(errors) == 1 and "control or invisible character" in errors[0]


def test_windows_line_endings_are_ordinary():
    result = check_hunting_kql("AlertInfo // every alert\r\n| summarize Alerts = count() by Severity\r\n")

    assert (result.errors, result.tables) == ([], ["AlertInfo"])


def test_a_non_ascii_name_is_refused_but_non_ascii_text_in_a_string_is_not():
    assert check_hunting_kql("AlertInfo | where Élan(Title)").errors == [
        "a non-ASCII character outside a string is not allowed: names and operators are ASCII"
    ]
    assert check_hunting_kql('AlertInfo | where Title has "Élan" // café').errors == []


def test_a_capitalised_function_parameter_is_neither_a_table_nor_a_column():
    result = check_hunting_kql(
        "let InHours = (Time: datetime) { hourofday(Time) };\nDeviceLogonEvents | where InHours(Timestamp) < 6"
    )

    assert (result.errors, result.unknown_columns, result.tables) == ([], [], ["DeviceLogonEvents"])


def test_a_name_read_as_a_table_is_not_also_reported_as_a_column():
    result = check_hunting_kql("AlertInfo | where AlertId in (SavedThing | project AlertId)")

    assert result.errors == ["Unknown Defender XDR tables: SavedThing."]
    assert result.unknown_columns == []


def test_multiplication_in_a_union_operand_is_not_a_wildcard():
    assert check_hunting_kql("union (AlertInfo | extend Twice = 2 * 3), AlertEvidence").errors == []


def test_an_empty_statement_is_refused():
    errors = check_hunting_kql("let A = 1;; AlertInfo").errors

    assert errors == ["only let statements may come before the query; found ';'"]


def test_an_unknown_column_is_reported_apart_from_the_errors():
    result = check_hunting_kql("AlertInfo\n| project Timestamp, Status")

    assert result.errors == []
    assert result.unknown_columns == ["Status"]


def test_a_valid_document_is_parsed_with_what_it_reads():
    checked = check_hunting_query(_document())

    assert checked.query.name == "alerts_by_severity"
    assert checked.query.lookback_hours == 24
    assert checked.tables == ["AlertInfo"]
    assert checked.columns == ["Severity"]
    assert checked.warnings == []


def test_an_unknown_column_warns_a_person_and_refuses_the_assistant():
    document = _document(query="AlertInfo\n| project Timestamp, Status")

    assert check_hunting_query(document).warnings == [
        "query: Status is not a column of AlertInfo in the Defender XDR catalog (a 2024 snapshot); check the name"
    ]
    assert _errors(document, assistant=True) == [
        "query: Status is not a column of AlertInfo in the Defender XDR catalog (a 2024 snapshot); check the name"
    ]


def test_a_table_that_is_not_collected_is_a_warning():
    checked = check_hunting_query(_document(), collected=frozenset({"DeviceProcessEvents"}))

    assert checked.warnings == ["query: AlertInfo is not in the telemetry inventory (TELEMETRY_TABLES); it may return nothing"]


def test_a_kql_problem_is_reported_under_query():
    assert _errors(_document(query="AlertInfo | evaluate bag_unpack(Title)")) == [
        "query: 'evaluate' is not allowed: plugins can reach outside the tables a reviewer sees"
    ]


def test_an_unexpected_key_and_a_missing_lookback_are_refused():
    document = _document(run_as="admin")
    del document["lookback_hours"]

    assert _errors(document) == ["lookback_hours: Field required", "run_as: Extra inputs are not permitted"]


def test_the_lookback_is_bounded():
    assert _errors(_document(lookback_hours=0)) == ["lookback_hours: Input should be greater than or equal to 1"]
    assert _errors(_document(lookback_hours=48), max_lookback_hours=24) == ["lookback_hours: at most 24 hours"]


def test_a_query_over_the_size_cap_is_refused():
    errors = _errors(_document(query="AlertInfo\n| where Title == \"" + "a" * 8000 + '"'))

    assert errors == ["query: String should have at most 8000 characters"]


def test_a_defender_query_takes_inputs_it_reads():
    schema = {"type": "object", "required": ["severity"],
              "properties": {"severity": {"type": "string", "enum": ["High", "Medium", "Low"]}}}
    query = "AlertInfo\n| where Severity == severity\n| summarize Alerts = count() by Category"

    checked = check_hunting_query(_document(input_schema=schema, query=query))

    assert (checked.tables, checked.columns, checked.warnings) == (["AlertInfo"], ["Severity", "Category"], [])
    assert check_hunting_query(_document(input_schema={"type": "object", "properties": {}})).query.input_schema


def test_an_input_schema_the_rules_refuse_is_not_saved():
    unused = {"type": "object", "required": ["severity"],
              "properties": {"severity": {"type": "string", "maxLength": 10}}}

    assert _errors(_document(input_schema=unused)) == [
        "input_schema.properties.severity: the query never reads 'severity'; a reviewer would think it filters"]
    assert _errors(_document(input_schema={"type": "array"})) == [
        'input_schema: must be a JSON Schema object with "type": "object"']
    assert _errors(_document(platform="xsiam", query="dataset = xdr_data\n| filter agent_hostname = host",
                             input_schema={**unused, "required": ["host"],
                                           "properties": {"host": {"type": "string", "maxLength": 9}}})) == [
        "input_schema: XSIAM queries take no inputs: XQL has no let statement to bind them to, so a value would have "
        "to be spliced into the query"]


def test_an_xsiam_document_is_checked_as_xql():
    checked = check_hunting_query(_document(platform="xsiam", query="dataset = xdr_data\n| fields agent_hostname"),
                                  collected=frozenset({"DeviceProcessEvents"}))

    assert (checked.tables, checked.columns, checked.warnings) == (["xdr_data"], ["agent_hostname"], [])
    stages = ("use one of: alter, arrayexpand, bin, comp, dataset, dedup, fields, filter, join, limit, preset, "
              "replacenull, sort, top, union, windowcomp")
    assert _errors(_document(platform="xsiam", query="AlertInfo\n| take 5")) == [
        "query: the query must start with 'dataset' or 'preset'",
        f"query: 'alertinfo' is not a stage these checks know; {stages}",
        f"query: 'take' is not a stage these checks know; {stages}"]


def test_an_unknown_xsiam_field_is_a_warning_for_a_person_and_an_error_for_the_assistant():
    document = _document(platform="xsiam", query="dataset = xdr_data\n| fields agent_hostname, made_up")
    message = "query: made_up is not a field of xdr_data in the synthetic XSIAM catalog (unchecked); check the name"

    assert check_hunting_query(document).warnings == [message]
    assert _errors(document, assistant=True) == [message]


def test_an_unknown_platform_is_refused():
    assert _errors(_document(platform="splunk")) == ["platform: Input should be 'defender' or 'xsiam'"]
