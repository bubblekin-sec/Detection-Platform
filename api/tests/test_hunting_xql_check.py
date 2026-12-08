"""The static XQL checks and the synthetic XSIAM catalog (assistant authoring increment 7.6.1). No database, no
network: nothing here runs XQL, so an accepted query may still be wrong on a tenant."""

from pathlib import Path

import pytest

from app.hunting import xql_catalog
from app.hunting.xql_check import check_hunting_xql
from stand_ins import xsiam_rules

CORPUS = Path(__file__).parent / "fixtures" / "hunting" / "xsiam"


def _corpus(folder: str, header: str) -> list:
    """Each query file with what its first line (`// datasets: ...` or `// refused: ...`) expects."""
    cases = []
    for path in sorted((CORPUS / folder).glob("*.xql")):
        first, _, body = path.read_text(encoding="utf-8").partition("\n")
        assert first.startswith(f"// {header}: "), path.name
        cases.append(pytest.param(body, first.removeprefix(f"// {header}: ").strip(), id=path.stem))
    return cases


@pytest.mark.parametrize(("xql", "datasets"), _corpus("accepted", "datasets"))
def test_an_accepted_corpus_query_passes_and_names_its_datasets(xql, datasets):
    result = check_hunting_xql(xql)

    assert result.errors == []
    assert result.unknown_columns == []
    assert result.tables == datasets.split(", ")


@pytest.mark.parametrize(("xql", "reason"), _corpus("refused", "refused"))
def test_a_refused_corpus_query_says_why(xql, reason):
    errors = check_hunting_xql(xql).errors

    assert any(reason in error for error in errors), errors


def test_the_corpus_covers_both_outcomes():
    assert len(_corpus("accepted", "datasets")) >= 5
    assert len(_corpus("refused", "refused")) >= 15


def test_fields_read_are_listed_in_the_order_used_and_unknown_ones_kept_apart():
    result = check_hunting_xql('dataset = xdr_data\n| filter agent_hostname = "a" and event_type = PROCESS\n'
                               "| fields _time, made_up_field, agent_id")

    assert (result.columns, result.unknown_columns, result.errors) == (
        ["agent_hostname", "event_type", "_time", "agent_id"], ["made_up_field"], [])


def test_aliases_values_functions_and_qualified_names_are_not_fields():
    result = check_hunting_xql(
        "dataset = xdr_data\n| alter host = lowercase(agent_hostname), bucket = 1\n"
        "| join (dataset = xdr_data | fields agent_id) as other other.agent_id = agent_id\n"
        "| filter event_type = ENUM.FILE and action_as_data -> name = \"x\"\n"
        "| comp count() as n by host, bucket")

    assert result.errors == []
    assert result.unknown_columns == []
    assert result.columns == ["agent_hostname", "agent_id", "event_type", "action_as_data"]


def test_equality_inside_a_filter_is_not_an_alias():
    result = check_hunting_xql("dataset = xdr_data\n| filter (agent_hostname = \"a\" or invented = 2)")

    assert (result.errors, result.unknown_columns) == ([], ["invented"])


def test_every_problem_is_reported_at_once():
    errors = check_hunting_xql("dataset = okta_raw | call saved | iploc x | target type = dataset t;").errors

    assert errors == [
        "';' is not allowed: one query only",
        "'target' is not allowed: writes its results to a dataset",
        "'call' is not allowed: runs a query saved in the tenant, which a reviewer can't see",
        "'iploc' is not a stage these checks know; use one of: alter, arrayexpand, bin, comp, dataset, dedup, "
        "fields, filter, join, limit, preset, replacenull, sort, top, union, windowcomp",
        "Unknown XSIAM datasets: okta_raw.",
    ]


def test_a_backslash_pair_in_a_string_ends_where_it_would_without_escapes():
    result = check_hunting_xql('dataset = xdr_data\n| filter action_file_path = "C:\\\\" | fields agent_id')

    assert (result.errors, result.columns) == ([], ["action_file_path", "agent_id"])


def test_the_fakes_correlation_rules_pass_except_the_one_on_a_dataset_the_catalog_lacks():
    results = {rule["rule_id"]: check_hunting_xql(rule["xql_query"]) for rule in xsiam_rules.rules()}

    assert [rule_id for rule_id, result in results.items() if not result.errors and not result.unknown_columns] == [
        3001, 3002, 3003]
    assert results[3004].errors == ["Unknown XSIAM datasets: cloud_audit_logs."]



def test_a_word_used_before_it_becomes_an_alias_is_still_a_field():
    result = check_hunting_xql("dataset = xdr_data\n| filter bogus = 1\n| comp count() as bogus by agent_id\n"
                               "| filter bogus > 2")

    assert (result.columns, result.unknown_columns) == (["agent_id"], ["bogus"])


def test_a_dataset_in_the_catalog_without_fields_yet_is_read(monkeypatch):
    monkeypatch.setitem(xql_catalog.DATASETS, "okta_sso_raw", frozenset())

    result = check_hunting_xql("dataset = okta_sso_raw\n| fields actor")

    assert (result.tables, result.columns, result.unknown_columns, result.errors) == (
        ["okta_sso_raw"], [], ["actor"], [])


def test_windows_line_endings_end_comments_and_lines_as_newlines_do():
    result = check_hunting_xql('dataset = xdr_data // a comment\r\n| filter agent_id = "a"\r\n| limit 5')

    assert (result.errors, result.columns) == ([], ["agent_id"])
