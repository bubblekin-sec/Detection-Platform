from datetime import datetime
from typing import Any

from sqlalchemy import JSON, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from workflow_engine.store import Run as WorkflowRun

SOURCE_SLUG_CONSTRAINT = "uq_sources_slug"


class Source(Base):
    __tablename__ = "sources"
    __table_args__ = (
        CheckConstraint("origin IN ('huntable_seed', 'user')", name="ck_sources_origin"),
        UniqueConstraint("slug", name=SOURCE_SLUG_CONSTRAINT),
        # The MVP fetches RSS only; the database enforces this even if two requests race past the API check.
        CheckConstraint("NOT active OR rss_url IS NOT NULL", name="ck_sources_active_needs_rss"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(200))
    url: Mapped[str] = mapped_column(String(2048))
    rss_url: Mapped[str | None] = mapped_column(String(2048))
    active: Mapped[bool] = mapped_column(default=True)
    check_frequency_seconds: Mapped[int] = mapped_column(Integer, default=3600)
    description: Mapped[str | None] = mapped_column(Text)
    # Fetch/scrape settings kept verbatim (Huntable's allow, robots, extract, discovery, ...) for later increments.
    config: Mapped[dict[str, Any]] = mapped_column(JSON().with_variant(JSONB(), "postgresql"), default=dict)
    origin: Mapped[str] = mapped_column(String(20))  # "huntable_seed" | "user"
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Article(Base):
    """One ingested document. Shared by every profile; runs (increment 4) reference it."""

    __tablename__ = "articles"
    __table_args__ = (
        # Both are unique so concurrent fetches can insert with ON CONFLICT DO NOTHING instead of racing.
        UniqueConstraint("url", name="uq_articles_url"),
        UniqueConstraint("content_hash", name="uq_articles_content_hash"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"), index=True)
    url: Mapped[str] = mapped_column(String(2048))  # canonical: no fragment or tracking parameters
    title: Mapped[str] = mapped_column(Text)
    author: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    content_text: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))  # sha256 of whitespace-normalized content_text
    word_count: Mapped[int] = mapped_column(Integer)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    source: Mapped[Source] = relationship()


JSONType = JSON().with_variant(JSONB(), "postgresql")
RUN_STATUSES = ("queued", "running", "filtered_out", "succeeded", "failed")
RUN_TRIGGERS = ("manual", "batch", "auto")
ACTIVE_RUN_CONSTRAINT = "uq_pipeline_runs_one_active"


class Profile(Base):
    """A team's view of the pipeline (detection first; vuln management, IR, leadership later)."""

    __tablename__ = "profiles"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(100), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProfileVersion(Base):
    """Immutable: editing a profile creates a new version, so past runs keep the settings they used."""

    __tablename__ = "profile_versions"
    __table_args__ = (UniqueConstraint("profile_id", "version", name="uq_profile_versions_profile_version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id"))
    version: Mapped[int] = mapped_column(Integer)
    definition: Mapped[dict[str, Any]] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    profile: Mapped[Profile] = relationship()


class WorkerHeartbeat(Base):
    """One row per running worker process, refreshed every poll and removed on a clean stop, so the UI can tell
    "queued behind a busy worker" from "queued with no worker at all"."""

    __tablename__ = "worker_heartbeats"

    worker_id: Mapped[str] = mapped_column(String(100), primary_key=True)  # host:pid
    provider: Mapped[str] = mapped_column(String(20))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class PipelineRun(Base):
    __tablename__ = "pipeline_runs"
    __table_args__ = (
        CheckConstraint(f"status IN {RUN_STATUSES}", name="ck_pipeline_runs_status"),
        CheckConstraint(f"trigger IN {RUN_TRIGGERS}", name="ck_pipeline_runs_trigger"),
        # At most one queued/running run per article and profile version.
        Index(
            ACTIVE_RUN_CONSTRAINT, "article_id", "profile_version_id", unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
        Index("ix_pipeline_runs_version_article", "profile_version_id", "article_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    article_id: Mapped[int] = mapped_column(ForeignKey("articles.id"), index=True)
    profile_version_id: Mapped[int] = mapped_column(ForeignKey("profile_versions.id"))
    status: Mapped[str] = mapped_column(String(20), index=True)
    # manual: UI click; batch: CLI queue-runs; auto: priority gate at fetch time (counts toward the daily cap).
    trigger: Mapped[str] = mapped_column(String(10), default="manual", server_default="manual")
    current_step: Mapped[str | None] = mapped_column(String(50))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # last progress, for stall detection
    # The worker (WorkerHeartbeat.worker_id) that claimed it: when that worker stops beating, the run is orphaned.
    claimed_by: Mapped[str | None] = mapped_column(String(100))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    profile_version: Mapped[ProfileVersion] = relationship()
    stages: Mapped[list["StageResult"]] = relationship(order_by="StageResult.id", cascade="all, delete-orphan")
    observables: Mapped[list["Observable"]] = relationship(order_by="Observable.id", cascade="all, delete-orphan")
    # Rules are records that outlive their run: no delete cascade from runs.
    rules: Mapped[list["DetectionRule"]] = relationship(order_by="DetectionRule.position")


class StageResult(Base):
    __tablename__ = "stage_results"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("pipeline_runs.id", ondelete="CASCADE"), index=True)
    stage: Mapped[str] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(20))  # passed | filtered | failed
    output: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    compiled_prompt: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(100))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cache_read_tokens: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Observable(Base):
    """One extracted item (command line, registry key, ...) with the quote that supports it."""

    __tablename__ = "observables"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("pipeline_runs.id", ondelete="CASCADE"), index=True)
    field_name: Mapped[str] = mapped_column(String(50))
    value: Mapped[str] = mapped_column(Text)
    evidence: Mapped[str] = mapped_column(Text)
    # False when the quote could not be found in the article: shown as a warning, excluded from rule generation.
    evidence_verified: Mapped[bool] = mapped_column()
    tags: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)


RULE_STATUSES = ("pending_review", "approved", "rejected")


class DetectionRule(Base):
    """A Sigma rule of record. Its id is the Sigma `id`, stable across edits and exports.

    It comes from exactly one place: a detection pipeline run (`run_id`), or a coverage workflow run that drafted it
    for a gap (`workflow_run_id`, with the behaviour it covers and the key that keeps re-runs from drafting it twice).
    """

    __tablename__ = "detection_rules"
    __table_args__ = (
        CheckConstraint(f"status IN {RULE_STATUSES}", name="ck_detection_rules_status"),
        CheckConstraint("(run_id IS NULL) <> (workflow_run_id IS NULL)", name="ck_detection_rules_one_origin"),
        UniqueConstraint("draft_key", name="uq_detection_rules_draft_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # UUID text, also the Sigma id
    # No cascade from either origin: rules are records.
    run_id: Mapped[int | None] = mapped_column(ForeignKey("pipeline_runs.id"), index=True)
    workflow_run_id: Mapped[int | None] = mapped_column(
        ForeignKey(WorkflowRun.id, name="fk_detection_rules_workflow_run_id"), index=True)
    # The behaviour a workflow draft covers, as the coverage report gave it: index, summary, quote, techniques,
    # platform, verdict, reason.
    behaviour: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    draft_key: Mapped[str | None] = mapped_column(String(100))  # unique; see app/workflows/drafts.py
    article_id: Mapped[int] = mapped_column(ForeignKey("articles.id"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)  # order within the run (largest group first)
    group_key: Mapped[dict[str, Any]] = mapped_column(JSONType)  # {"platform": ..., "telemetry_category": ...}
    observable_ids: Mapped[list[int]] = mapped_column(JSONType, default=list)
    title: Mapped[str] = mapped_column(Text)
    level: Mapped[str | None] = mapped_column(String(20))
    sigma_yaml: Mapped[str] = mapped_column(Text)
    sigma_hash: Mapped[str] = mapped_column(String(64))
    rationale: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="pending_review", index=True)
    reviewer_note: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # An earlier rule with the same log source and near-identical detection values (app/detection/dedup.py).
    duplicate_of: Mapped[str | None] = mapped_column(ForeignKey("detection_rules.id", ondelete="SET NULL"), index=True)
    duplicate_similarity: Mapped[float | None] = mapped_column(Float)

    queries: Mapped[list["RuleQuery"]] = relationship(order_by="RuleQuery.id", cascade="all, delete-orphan")
    duplicate: Mapped["DetectionRule | None"] = relationship(remote_side=[id], lazy="joined", join_depth=1)


class RuleQuery(Base):
    """A query artifact for one SIEM target. New targets or strategies add rows, not columns."""

    __tablename__ = "rule_queries"

    id: Mapped[int] = mapped_column(primary_key=True)
    rule_id: Mapped[str] = mapped_column(ForeignKey("detection_rules.id", ondelete="CASCADE"), index=True)
    target: Mapped[str] = mapped_column(String(50))  # defender_xdr; later sentinel, splunk
    origin: Mapped[str] = mapped_column(String(20))  # converted | llm | human_edit
    query_text: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20))  # ok | failed
    error: Mapped[str | None] = mapped_column(Text)
    warnings: Mapped[list[str]] = mapped_column(JSONType, default=list)
    source_sigma_hash: Mapped[str] = mapped_column(String(64))  # stale when it differs from the rule's sigma_hash
    llm_model: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ArticleScore(Base):
    """Priority score of one article under one profile version (keyword lists belong to the profile)."""

    __tablename__ = "article_scores"
    __table_args__ = (
        UniqueConstraint("article_id", "profile_version_id", name="uq_article_scores_article_version"),
        Index("ix_article_scores_version_score", "profile_version_id", text("score DESC")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    article_id: Mapped[int] = mapped_column(ForeignKey("articles.id", ondelete="CASCADE"))
    profile_version_id: Mapped[int] = mapped_column(ForeignKey("profile_versions.id"))
    score: Mapped[float] = mapped_column()
    breakdown: Mapped[dict[str, Any]] = mapped_column(JSONType)  # {bucket: {"terms": [...], "points": float}}
    scorer: Mapped[str] = mapped_column(String(20))  # algorithm tag, e.g. regex-v1
    scored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HuntingQueryVersion(Base):
    """A saved hunting query (app/hunting/saved.py): query text a person reviewed, served to workflows as a tool
    under its name. Versions never change; the latest one is the tool. Host-side, like DataQueryVersion, and a table
    of its own (assistant authoring decision 20) so its saves can be authorised more strictly."""

    __tablename__ = "hunting_query_versions"
    __table_args__ = (UniqueConstraint("name", "version", name="uq_hunting_query_versions_name_version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(63), index=True)  # the tool name
    version: Mapped[int] = mapped_column(Integer)
    document: Mapped[dict[str, Any]] = mapped_column(JSONType)
    author: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


HUNTING_CALL_STATUSES = ("running", "succeeded", "failed", "not_sent", "refused")
# A saved hunting query, or one of the platform read tools (app/hunting/reads.py)
HUNTING_CALL_KINDS = ("hunting_query", "alerts", "detection_rules")


class HuntingQueryCall(Base):
    """One call a workflow step made to a security platform (app/hunting/calls.py): a saved hunting query, or a read
    of its alerts or detection rules. The audit trail, and what HUNTING_MAX_CALLS_PER_DAY counts (assistant authoring
    decision 26). `refused` (the cap) and `not_sent` (signing in failed) never reached the platform and don't count;
    `running` is one whose worker stopped before it answered, and still counts."""

    __tablename__ = "hunting_query_calls"
    __table_args__ = (
        CheckConstraint(f"status IN {HUNTING_CALL_STATUSES}", name="ck_hunting_query_calls_status"),
        CheckConstraint(f"kind IN {HUNTING_CALL_KINDS}", name="ck_hunting_query_calls_kind"),
        CheckConstraint("(kind = 'hunting_query') = (query_version IS NOT NULL)",
                        name="ck_hunting_query_calls_version"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    platform: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(30), server_default="hunting_query")
    # The saved query's name and version, or the read tool's name (no version: a code tool)
    query_name: Mapped[str] = mapped_column(String(63))
    query_version: Mapped[int | None] = mapped_column(Integer)
    # What was asked, so the trail says so after its run is gone: a read tool's validated input (enums and integers),
    # or a hunting query's input values as {"inputs": {...}} (strings of up to 1,000 characters a model may have chosen)
    request: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    # The workflow run and step that called it; no foreign key, so the trail outlives a deleted run.
    run_id: Mapped[int | None] = mapped_column(Integer)
    step_id: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    row_count: Mapped[int | None] = mapped_column(Integer)  # rows the platform returned, before the tool's caps
    error: Mapped[str | None] = mapped_column(Text)


LOOKUP_CALL_STATUSES = ("running", "succeeded", "not_found", "failed", "not_sent", "refused", "cached")


class LookupCall(Base):
    """One indicator a workflow step looked up in an outside service such as VirusTotal (app/enrichment/calls.py): the
    audit trail of what left the network, what VIRUSTOTAL_MAX_CALLS_PER_DAY and _PER_MINUTE count, and the cache.
    `cached` (answered from an earlier lookup), `refused` (a cap) and `not_sent` (not configured) never reached the
    service and don't count; `running` is one whose worker stopped before it answered, and still counts. `result` is
    the tool's cleaned summary of a `succeeded` or `not_found` answer, which a later lookup within LOOKUP_CACHE_HOURS
    reuses; never the service's raw answer."""

    __tablename__ = "lookup_calls"
    __table_args__ = (
        CheckConstraint(f"status IN {LOOKUP_CALL_STATUSES}", name="ck_lookup_calls_status"),
        Index("ix_lookup_calls_indicator", "provider", "indicator_type", "indicator", "finished_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(20))
    indicator_type: Mapped[str] = mapped_column(String(10))
    indicator: Mapped[str] = mapped_column(String(2048))  # as sent (app/enrichment/indicators.py)
    # The workflow run and step that asked; no foreign key, so the trail outlives a deleted run.
    run_id: Mapped[int | None] = mapped_column(Integer)
    step_id: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONType)


REVIEW_REQUEST_STATUSES = ("waiting", "approved", "rejected")


class ReviewRequest(Base):
    """A decision a workflow asks a person for (app/workflows/reviews.py): filed by a `request_review` step, the last
    of its run, which finishes; the request waits until someone approves or rejects it, once. One per re-run chain,
    step, subject and decision material. Host-side, not a `wf_` table."""

    __tablename__ = "review_requests"
    __table_args__ = (
        CheckConstraint(f"status IN {REVIEW_REQUEST_STATUSES}", name="ck_review_requests_status"),
        UniqueConstraint("origin_run_id", "step_id", "subject", "material_hash", name="uq_review_requests_material"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # The run that filed it, and the first run of its re-run chain (the key). No cascade: decisions are records.
    run_id: Mapped[int] = mapped_column(ForeignKey(WorkflowRun.id, name="fk_review_requests_run_id"), index=True)
    origin_run_id: Mapped[int] = mapped_column(ForeignKey(WorkflowRun.id, name="fk_review_requests_origin_run_id"))
    step_id: Mapped[str] = mapped_column(String(200))
    subject: Mapped[str] = mapped_column(String(200), default="")  # what is decided, when one step asks about several
    title: Mapped[str] = mapped_column(String(200))
    question: Mapped[str] = mapped_column(Text)
    material_hash: Mapped[str] = mapped_column(String(64))
    # Wired from earlier steps: tenant rows, a model's findings. Untrusted; shown as data.
    evidence: Mapped[Any] = mapped_column(JSONType, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="waiting", index=True)
    note: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[str | None] = mapped_column(String(200))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReviewRequestRun(Base):
    """Each run whose step asked for a review request: the one that filed it and every re-run that found it."""

    __tablename__ = "review_request_runs"

    review_request_id: Mapped[int] = mapped_column(
        ForeignKey("review_requests.id", name="fk_review_request_runs_review_request_id"), primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey(WorkflowRun.id, name="fk_review_request_runs_run_id"), primary_key=True, index=True)


class DataQueryVersion(Base):
    """A saved data query (app/workflows/saved_queries.py), served as a tool under its name. Versions never change;
    the latest one is the tool. Host-side on purpose (assistant authoring decision 13): not an engine definition."""

    __tablename__ = "data_query_versions"
    __table_args__ = (UniqueConstraint("name", "version", name="uq_data_query_versions_name_version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(63), index=True)  # the tool name
    version: Mapped[int] = mapped_column(Integer)
    document: Mapped[dict[str, Any]] = mapped_column(JSONType)
    author: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
