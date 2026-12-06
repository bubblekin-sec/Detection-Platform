"""Data queries (app/workflows/data_queries.py): structured, read-only queries over allowlisted datasets."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, literal_column, select, text
from sqlalchemy.exc import DBAPIError

from app.models import Article, ArticleScore, DetectionRule, PipelineRun, Source, StageResult
from app.profiles.seed import latest_version, seed_profiles
from app.workflows.data_queries import READER_ROLE, read_only, run_data_query, validate_data_query
from app.workflows.datasets import DATASETS, Dataset, DatasetField
from workflow_engine import Invalid, ToolError

BY_SOURCE = {
    "name": "intake_by_source",
    "description": "Articles fetched in the last `hours`, by source.",
    "dataset": "articles",
    "input_schema": {"type": "object", "properties": {"hours": {"type": "integer", "minimum": 1, "maximum": 720}},
                     "required": ["hours"]},
    "where": [{"field": "fetched_at", "op": "within_hours", "value": "$input.hours"}],
    "group_by": ["source"],
    "aggregates": [{"name": "articles", "fn": "count"}, {"name": "avg_words", "fn": "avg", "field": "word_count"}],
    "order_by": [{"field": "articles", "desc": True}, {"field": "source"}],
}


def _source(db_session, slug):
    source = Source(slug=slug, name=slug.title(), url=f"https://{slug}.example.com/", rss_url=f"https://{slug}.example.com/f", active=True,
                    check_frequency_seconds=3600, config={}, origin="user")
    db_session.add(source)
    db_session.flush()
    return source


def _article(db_session, source, n, words, hours_ago):
    db_session.add(Article(source_id=source.id, url=f"https://{source.slug}.example.com/{n}", title=f"Article {n}",
                           content_text="secret body text", content_hash=f"h{n}", word_count=words,
                           fetched_at=datetime.now(UTC) - timedelta(hours=hours_ago)))
    db_session.flush()


def test_a_grouped_query_counts_the_window_by_source(db_session, test_settings):
    one, two = _source(db_session, "one"), _source(db_session, "two")
    _article(db_session, one, 1, 40, hours_ago=1)
    _article(db_session, one, 2, 60, hours_ago=2)
    _article(db_session, two, 3, 10, hours_ago=3)
    _article(db_session, two, 4, 99, hours_ago=30)  # outside the window
    db_session.commit()

    result = run_data_query(db_session, validate_data_query(BY_SOURCE), {"hours": 24}, test_settings)

    assert result == {"query": "intake_by_source", "row_count": 2, "truncated": False, "rows": [
        {"source": "one", "articles": 2, "avg_words": 50.0},
        {"source": "two", "articles": 1, "avg_words": 10.0},
    ]}


def test_selected_rows_stop_at_the_row_cap(db_session, test_settings):
    source = _source(db_session, "one")
    for n in range(5):
        _article(db_session, source, n, n, hours_ago=1)
    db_session.commit()
    query = validate_data_query({"name": "recent_titles", "description": "Recent titles.", "dataset": "articles",
                                 "select": ["title", "word_count", "fetched_at"],
                                 "order_by": [{"field": "word_count"}]})

    result = run_data_query(db_session, query, {}, test_settings.model_copy(update={"data_query_max_rows": 3}))

    assert result["truncated"] is True
    assert [row["word_count"] for row in result["rows"]] == [0, 1, 2]
    assert isinstance(result["rows"][0]["fetched_at"], str)  # JSON-ready


def test_fields_outside_the_dataset_are_refused_with_every_problem():
    bad = {**BY_SOURCE, "group_by": ["content_text"],
           "where": [{"field": "fetched_at", "op": "within_hours", "value": "$input.days"}],
           "order_by": [{"field": "nope"}]}

    with pytest.raises(Invalid) as caught:
        validate_data_query(bad)

    errors = caught.value.errors
    assert any(error.startswith("group_by.0: no field 'content_text' in dataset 'articles'; available:") for error in errors)
    assert "where.0.value: $input.days is not a required input" in errors
    assert "order_by.0.field: 'nope' is neither a grouped field nor an aggregate" in errors
    assert not any("content_text" in error.split("available:")[-1] for error in errors)


def test_a_query_must_either_select_or_aggregate():
    with pytest.raises(Invalid) as caught:
        validate_data_query({"name": "both", "description": "x", "dataset": "articles", "select": ["title"],
                             "group_by": ["source"], "aggregates": [{"name": "n", "fn": "count"}]})
    assert caught.value.errors == ["select: give either select, or group_by and aggregates, not both"]


def test_an_unknown_dataset_is_refused():
    with pytest.raises(Invalid) as caught:
        validate_data_query({"name": "q_one", "description": "x", "dataset": "secrets", "select": ["a"]})
    assert caught.value.errors[0].startswith("dataset: no dataset 'secrets'; available: articles")


def test_input_is_validated_against_the_input_schema(db_session, test_settings):
    with pytest.raises(ToolError, match="hours"):
        run_data_query(db_session, validate_data_query(BY_SOURCE), {"hours": 0}, test_settings)


def test_a_query_that_runs_too_long_is_stopped(db_session, test_settings):
    slow = Dataset(name="slow", description="Test only.",
                   source=lambda: select(literal_column("1").label("one"), func.pg_sleep(1).label("slept")).subquery(),
                   fields={"one": DatasetField(lambda s: s.source.c.one, "integer", "One."),
                           "slept": DatasetField(lambda s: s.source.c.slept, "string", "Sleeps.")})
    datasets = {**DATASETS, "slow": slow}
    query = validate_data_query({"name": "slow_one", "description": "x", "dataset": "slow", "select": ["one", "slept"]},
                                datasets)
    settings = test_settings.model_copy(update={"data_query_timeout_seconds": 0.05})

    with pytest.raises(ToolError, match="ran longer than 0.05 s"):
        run_data_query(db_session, query, {}, settings, datasets)


def test_the_query_transaction_cannot_write(db_session):
    with pytest.raises(DBAPIError, match="read-only"):
        with read_only(db_session, timeout_seconds=5):
            db_session.execute(text("insert into sources (slug, name, url, active, check_frequency_seconds, config, "
                                    "origin) values ('x', 'x', 'x', true, 1, '{}', 'user')"))
    assert db_session.scalar(select(func.count()).select_from(Source)) == 0


def _rows(db_session, settings, document, given=None):
    return run_data_query(db_session, validate_data_query({"name": "q_test", "description": "x", "dataset": "articles",
                                                           **document}), given or {}, settings)


@pytest.mark.parametrize(("rows", "limit", "cap", "returned", "truncated"), [
    (3, None, 3, 3, False),  # exactly the cap: nothing was cut
    (5, 2, 3, 2, False),  # the query's own limit, under the cap, is not a cut
    (5, 10, 3, 3, True),  # a limit over the cap is cut at the cap
])
def test_the_cap_and_a_query_limit(db_session, test_settings, rows, limit, cap, returned, truncated):
    source = _source(db_session, "one")
    for n in range(rows):
        _article(db_session, source, n, n, hours_ago=1)
    db_session.commit()

    result = _rows(db_session, test_settings.model_copy(update={"data_query_max_rows": cap}),
                   {"select": ["id"], "order_by": [{"field": "id"}], "limit": limit})

    assert (result["row_count"], len(result["rows"]), result["truncated"]) == (returned, returned, truncated)


def test_filters_and_aggregates_compile_and_run(db_session, test_settings):
    one, two = _source(db_session, "one"), _source(db_session, "two")
    _article(db_session, one, 1, 10, hours_ago=1)
    _article(db_session, one, 2, 30, hours_ago=2)
    _article(db_session, two, 3, 20, hours_ago=50)
    db_session.commit()
    since = (datetime.now(UTC) - timedelta(hours=10)).replace(tzinfo=None).isoformat()  # no offset: read as UTC

    assert _rows(db_session, test_settings, {
        "where": [{"field": "source", "op": "in", "value": ["one", "two"]},
                  {"field": "published_at", "op": "is_null", "value": True},
                  {"field": "fetched_at", "op": "gte", "value": since}],
        "aggregates": [{"name": "n", "fn": "count"}, {"name": "sources", "fn": "count_distinct", "field": "source"},
                       {"name": "fewest", "fn": "min", "field": "word_count"},
                       {"name": "latest", "fn": "max", "field": "fetched_at"}],
    })["rows"] == [{"n": 2, "sources": 1, "fewest": 10, "latest": _rows(db_session, test_settings, {
        "select": ["fetched_at"], "where": [{"field": "id", "op": "eq", "value": 1}]})["rows"][0]["fetched_at"]}]


def test_a_date_time_input_is_parsed_when_the_step_runs(db_session, test_settings):
    document = {"input_schema": {"type": "object", "properties": {"since": {"type": "string"}}, "required": ["since"]},
                "where": [{"field": "fetched_at", "op": "gte", "value": "$input.since"}],
                "aggregates": [{"name": "n", "fn": "count"}]}

    assert _rows(db_session, test_settings, document, {"since": "2026-01-01T00:00:00+00:00"})["rows"] == [{"n": 0}]
    with pytest.raises(ToolError, match="ISO 8601"):
        _rows(db_session, test_settings, document, {"since": "last week"})


@pytest.mark.parametrize("hours", [-1, 10**11])
def test_an_unbounded_hours_input_out_of_range_is_a_tool_error(db_session, test_settings, hours):
    document = {**BY_SOURCE, "input_schema": {"type": "object", "properties": {"hours": {"type": "integer"}},
                                              "required": ["hours"]}}
    with pytest.raises(ToolError, match="within_hours takes"):
        run_data_query(db_session, validate_data_query(document), {"hours": hours}, test_settings)


@pytest.mark.parametrize(("change", "error"), [
    ({"input_schema": {"type": "object", "properties": {"hours": {"type": "string"}}, "required": ["hours"]}},
     "where.0.value: input 'hours' is string; this needs integer or number"),
    ({"where": [{"field": "source", "op": "in", "value": "$input.hours"}]},
     "where.0.value: in takes a list of values, not an input"),
    ({"where": [{"field": "word_count", "op": "within_hours", "value": 5}]},
     "where.0.value: within_hours applies to a datetime field only"),
    ({"where": [{"field": "word_count", "op": "eq", "value": "5"}]}, "where.0.value: needs an integer value"),
    ({"aggregates": [{"name": "w", "fn": "avg", "field": "source"}]},
     "aggregates.0.field: avg needs a numeric field; 'source' is string"),
    ({"aggregates": [{"name": "source", "fn": "count"}]}, "aggregates.0.name: 'source' is already a column of the result"),
    ({"aggregates": [{"name": "w", "fn": "max"}]}, "aggregates.0.field: max needs a field"),
    ({"limit": "10"}, "limit: Input should be a valid integer"),
])
def test_validation_messages(change, error):
    with pytest.raises(Invalid) as caught:
        validate_data_query({**BY_SOURCE, "order_by": [], **change})
    assert error in caught.value.errors


def test_a_bad_input_schema_is_not_also_blamed_on_its_references():
    with pytest.raises(Invalid) as caught:
        validate_data_query({**BY_SOURCE, "input_schema": {**BY_SOURCE["input_schema"], "additionalProperties": True}})
    assert all(error.startswith("input_schema") for error in caught.value.errors)


def test_a_count_with_no_grouping_is_one_row(db_session, test_settings):
    assert _rows(db_session, test_settings, {"aggregates": [{"name": "n", "fn": "count"}]})["rows"] == [{"n": 0}]


def test_the_session_is_usable_after_a_timeout(db_session, test_settings):
    test_a_query_that_runs_too_long_is_stopped(db_session, test_settings)
    assert db_session.scalar(select(func.count()).select_from(Source)) == 0


def test_read_only_refuses_a_session_with_an_open_transaction(db_session):
    _source(db_session, "pending")  # flushed, not committed

    with pytest.raises(RuntimeError, match="no open transaction"):
        with read_only(db_session, timeout_seconds=5):
            pass
    db_session.commit()
    assert db_session.scalar(select(func.count()).select_from(Source)) == 1  # the caller's work survived


def test_a_query_runs_as_the_reader_role_which_cannot_read_article_text(db_session):
    with read_only(db_session, timeout_seconds=5):
        assert db_session.scalar(text("select current_user")) == READER_ROLE
        db_session.execute(text("select id, title, url, word_count, fetched_at, published_at, source_id from articles"))
        db_session.execute(text("select id, slug, name from sources"))
    with pytest.raises(DBAPIError, match="permission denied"):
        with read_only(db_session, timeout_seconds=5):
            db_session.execute(text("select content_text from articles"))
    with pytest.raises(DBAPIError, match="permission denied"):
        with read_only(db_session, timeout_seconds=5):
            db_session.execute(text("select config from sources"))


@pytest.mark.parametrize("table, column", [
    ("profile_versions", "definition"), ("stage_results", "output"), ("stage_results", "compiled_prompt"),
    ("pipeline_runs", "error"), ("detection_rules", "sigma_yaml"),
    ("detection_rules", "rationale"), ("detection_rules", "reviewer_note"), ("detection_rules", "behaviour"),
])
def test_the_reader_role_cannot_read_what_no_dataset_offers(db_session, table, column):
    # migration 0020 grants columns, never whole tables: prompts, model output and rule bodies stay unreadable
    with pytest.raises(DBAPIError, match="permission denied"):
        with read_only(db_session, timeout_seconds=5):
            db_session.execute(text(f"select {column} from {table}"))


def test_a_missing_reader_role_is_a_tool_error_not_a_fallback(db_session):
    with pytest.raises(ToolError, match="role 'no_such_reader' .* migrations"):
        with read_only(db_session, timeout_seconds=5, role="no_such_reader"):
            pass
    assert db_session.scalar(text("select current_user")) != "no_such_reader"


def _one_of_everything(db_session):
    """An article with a score, a finished run with two stages, and a rule: a row in every dataset."""
    seed_profiles(db_session)
    version = latest_version(db_session, "detection")
    _article(db_session, _source(db_session, "one"), 1, 10, hours_ago=1)
    article = db_session.scalars(select(Article)).one()
    db_session.add(ArticleScore(article_id=article.id, profile_version_id=version.id, score=90.0, breakdown={},
                                scorer="test"))
    run = PipelineRun(article_id=article.id, profile_version_id=version.id, status="succeeded", trigger="auto")
    db_session.add(run)
    db_session.flush()
    now = datetime.now(UTC)
    for stage, tokens in (("relevance", 100), ("extraction", 250)):
        db_session.add(StageResult(run_id=run.id, stage=stage, status="passed", output={}, model="m",
                                   input_tokens=tokens, output_tokens=tokens // 10, started_at=now, finished_at=now))
    db_session.add(DetectionRule(id="00000000-0000-4000-8000-000000000001", run_id=run.id, article_id=article.id,
                                 group_key={}, observable_ids=[], title="Rule", level="high", sigma_yaml="title: x",
                                 sigma_hash="h", status="approved"))
    db_session.commit()
    return article, version


@pytest.mark.parametrize("name", sorted(DATASETS))
def test_every_dataset_field_is_readable_as_the_reader_role(db_session, test_settings, name):
    """Ties the grants in migrations 0018 and 0020 to the fields datasets.py offers."""
    _one_of_everything(db_session)
    fields = DATASETS[name].fields
    query = validate_data_query({"name": "every_field", "description": "x", "dataset": name, "select": list(fields),
                                 **({"profile": "detection"} if any(f.profile for f in fields.values()) else {})})

    assert run_data_query(db_session, query, {}, test_settings)["row_count"] == 1


def test_profile_fields_group_and_report_the_version_they_used(db_session, test_settings):
    article, version = _one_of_everything(db_session)
    _article(db_session, db_session.get(Source, article.source_id), 2, 10, hours_ago=1)  # unscored, never run
    db_session.commit()

    result = _rows(db_session, test_settings, {
        "profile": "detection", "group_by": ["high_priority", "extracted", "finished_run"],
        "aggregates": [{"name": "n", "fn": "count"}, {"name": "best", "fn": "max", "field": "priority_score"}],
        "order_by": [{"field": "n"}, {"field": "high_priority"}]})

    assert result["profile"] == {"slug": "detection", "version": version.version,
                                 "priority_threshold": version.definition["priority"]["threshold"]}
    assert sorted(result["rows"], key=lambda row: row["extracted"]) == [
        {"high_priority": None, "extracted": False, "finished_run": False, "n": 1, "best": None},
        {"high_priority": True, "extracted": True, "finished_run": True, "n": 1, "best": 90.0},
    ]


def test_a_run_reports_its_stages_and_tokens_and_a_rule_its_origin(db_session, test_settings):
    _one_of_everything(db_session)

    runs = run_data_query(db_session, validate_data_query({
        "name": "runs_q", "description": "x", "dataset": "pipeline_runs",
        "select": ["profile", "trigger", "relevance_status", "extraction_status", "rule_generation_status",
                   "input_tokens", "output_tokens"]}), {}, test_settings)
    rules = run_data_query(db_session, validate_data_query({
        "name": "rules_q", "description": "x", "dataset": "detection_rules", "group_by": ["origin", "status"],
        "aggregates": [{"name": "n", "fn": "count"}]}), {}, test_settings)

    assert runs["rows"] == [{"profile": "detection", "trigger": "auto", "relevance_status": "passed",
                             "extraction_status": "passed", "rule_generation_status": None,
                             "input_tokens": 350, "output_tokens": 35}]
    assert "profile" not in runs
    assert rules["rows"] == [{"origin": "pipeline", "status": "approved", "n": 1}]


def test_an_unknown_profile_is_a_tool_error_and_leaves_no_transaction_open(db_session, test_settings):
    with pytest.raises(ToolError, match="No profile 'nope'"):
        _rows(db_session, test_settings, {"profile": "nope", "select": ["scored"]})
    assert not db_session.in_transaction()


@pytest.mark.parametrize(("change", "error"), [
    ({"select": ["title", "high_priority"]},
     "profile: high_priority depend on a profile; name it (for example 'detection')"),
    ({"profile": "detection", "select": ["title"]},
     "profile: no field of this query depends on a profile; leave profile out"),
    ({"aggregates": [{"name": "n", "fn": "count_true", "field": "word_count"}]},
     "aggregates.0.field: count_true needs a boolean field; 'word_count' is integer"),
    ({"profile": "detection", "group_by": ["source"], "aggregates": [{"name": "m", "fn": "max", "field": "scored"}]},
     "aggregates.0.field: max doesn't apply to a boolean field; use count_true"),
])
def test_profile_and_count_true_validation(change, error):
    with pytest.raises(Invalid) as caught:
        validate_data_query({"name": "q_test", "description": "x", "dataset": "articles", **change})
    assert error in caught.value.errors


def test_an_aggregate_named_like_a_profile_field_needs_no_profile(db_session, test_settings):
    result = _rows(db_session, test_settings, {"group_by": ["source"], "aggregates": [{"name": "scored", "fn": "count"}],
                                               "order_by": [{"field": "scored", "desc": True}]})
    assert result["rows"] == [] and "profile" not in result


def test_high_priority_needs_a_threshold_but_other_profile_fields_do_not(db_session, test_settings):
    _one_of_everything(db_session)
    version = latest_version(db_session, "detection")
    version.definition = {**version.definition, "priority": {**version.definition["priority"], "threshold": None}}
    db_session.commit()

    assert _rows(db_session, test_settings, {"profile": "detection", "select": ["scored"]})["rows"] == [{"scored": True}]
    with pytest.raises(ToolError, match="has no priority threshold"):
        _rows(db_session, test_settings, {"profile": "detection", "select": ["high_priority"]})
