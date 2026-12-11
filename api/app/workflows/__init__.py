"""This platform's side of the workflow engine: its tools, catalog, model client, limits, identity and HTTP routes.

The engine itself is `workflow_engine/` and knows nothing about this app. Everything here is what a different host
(the enterprise platform) writes its own version of; see docs/enterprise-handoff.md ("Porting the workflow engine").
"""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

from sqlalchemy import literal, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.enrichment.calls import LookupLog
from app.enrichment.tools import LookupClient, register_enrichment_tools
from app.hunting.calls import CallLog
from app.hunting.client import PlatformClient
from app.hunting.reads import register_platform_reads
from app.pipeline.workers import live_worker
from app.workflows.hunting_drafts import register_hunting_draft_tools
from app.workflows.query_drafts import register_query_draft_tools
from app.workflows.run_proposals import tenant_refusal
from app.workflows.saved_queries import SavedQueryRegistry
from app.workflows.drafts import DraftSink, ReviewQueueSink, register_draft_tools
from app.workflows.reviews import register_review_tools
from app.workflows.tools import register_tools
from workflow_engine import Caps, RunnerSettings, load_json_catalog, register_builtin_tools
from workflow_engine.assistant_tools import register_assistant_tools
from workflow_engine.attack import default_catalog
from workflow_engine.store import RunnerAlive

# No sign-in yet: every author and run-starter is recorded as this. The enterprise passes the signed-in user.
LOCAL_IDENTITY = "local"


def build_registry(
    session_factory: sessionmaker[Session], settings: Settings, sink: DraftSink | None = None,
    hunting: Mapping[str, PlatformClient] | None = None, lookups: Mapping[str, LookupClient] | None = None,
) -> SavedQueryRegistry:
    """This app's tools plus the engine's built-in and assistant ones, with the catalog from WORKFLOW_CATALOG_PATH.
    Drafted rules go to `sink`, by default the review queue. Saved data queries are tools too (saved_queries.py), and so are
    saved hunting queries; they and the platform read tools (app/hunting/reads.py) can reach a security platform
    only through the clients in `hunting`: the worker passes app.hunting.factory.build_hunting_clients(settings);
    nothing else passes any. Lookups in outside services (app/enrichment/) likewise go only through `lookups`, which
    the worker builds with app.enrichment.factory.build_lookup_clients(settings)."""
    registry = SavedQueryRegistry(session_factory, settings, hunting)
    register_tools(registry, session_factory)
    register_platform_reads(registry, hunting or {}, settings, CallLog(session_factory, settings))
    register_enrichment_tools(registry, lambda: settings.internal_domains, dict(lookups or {}),
                              LookupLog(session_factory, settings), lookup_limits(settings))
    attack = default_catalog()
    register_draft_tools(registry, session_factory, sink or ReviewQueueSink(session_factory), attack)
    register_review_tools(registry, session_factory)  # a person's decision, filed by a workflow's last step
    register_builtin_tools(registry, catalog=load_json_catalog(settings.workflow_catalog_path, attack=attack), attack=attack)
    # read, check and draft definitions, and propose runs a person starts; never run
    register_assistant_tools(registry, session_factory, caps(settings), run_refusal=tenant_refusal(session_factory))
    register_query_draft_tools(registry, session_factory, lambda: datetime.now(UTC))  # the assistant's query drafts
    register_hunting_draft_tools(registry, session_factory, settings, lambda: datetime.now(UTC))  # and hunting ones
    return registry


def lookup_limits(settings: Settings) -> str:
    """The lookup tool's limits in words, for its description (API and worker read the same settings)."""
    cache = (f"an answer is reused for {settings.lookup_cache_hours} hours" if settings.lookup_cache_hours
             else "answers are not reused")
    return (f"at most {settings.virustotal_max_calls_per_day} lookups a day and {settings.virustotal_max_calls_per_minute} "
            f"a minute (a lookup waits for the minute's to free up), and {cache}")


def caps(settings: Settings) -> Caps:
    return Caps(max_token_budget=settings.workflow_max_token_budget, max_steps=settings.workflow_max_steps,
                max_turns=settings.workflow_max_turns,
                max_triggered_runs_per_day=settings.workflow_triggered_runs_max_per_day)


def runner_alive(session_factory: sessionmaker[Session]) -> RunnerAlive:
    """Whether a runner id is a live worker: workflow runs are claimed under the worker's heartbeat id, so a run whose
    worker died is failed (or cancellable) within the heartbeat window, as pipeline runs are."""

    def alive(runner_id: str) -> bool:
        with session_factory() as session:
            return bool(session.scalar(select(live_worker(literal(runner_id)))))

    return alive


def runner_settings(settings: Settings, session_factory: sessionmaker[Session]) -> RunnerSettings:
    return RunnerSettings(stale_after=timedelta(seconds=settings.run_stale_after_seconds),
                          is_alive=runner_alive(session_factory))
