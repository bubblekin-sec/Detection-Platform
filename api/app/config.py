from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Matches docker-compose.yml's laptop-only database. Deployed environments must set DATABASE_URL.
LOCAL_DATABASE_URL = "postgresql+psycopg://detection:detection@127.0.0.1:5432/detection"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "Detection Platform API"
    database_url: str = LOCAL_DATABASE_URL
    database_connect_timeout_seconds: int = 5

    # Outbound feed / article fetching (app/sources/fetch.py). A generic agent string, no personal details.
    fetch_timeout_seconds: float = 15
    fetch_user_agent: str = "DetectionPlatform/0.1 (threat intelligence feed reader)"
    fetch_max_bytes: int = 20_000_000  # full-content feeds (e.g. Elastic Security Labs) exceed 5 MB

    # LLM (app/llm/factory.py). Only the worker builds a client; the API never calls a model.
    llm_provider: Literal["anthropic", "openai", "offline"] = "anthropic"
    anthropic_api_key: SecretStr | None = None  # from ANTHROPIC_API_KEY; SecretStr keeps it out of reprs and logs
    # LLM_PROVIDER=openai: any OpenAI-compatible endpoint (an Azure AI Foundry deployment's
    # https://<resource>.openai.azure.com/openai/v1/). No default, so data never goes to a public API by omission.
    # The model settings below then name deployments, not Claude models.
    openai_base_url: str | None = None
    openai_api_key: SecretStr | None = None
    openai_reasoning_effort: bool = True  # send the effort settings as reasoning_effort; false if a deployment rejects it
    llm_timeout_seconds: float = 300  # Opus extraction with thinking can take minutes
    relevance_model: str = "claude-haiku-5-5"
    relevance_effort: Literal["low", "medium", "high"] = "low"
    extraction_model: str = "claude-opus-5-5"
    extraction_effort: Literal["low", "medium", "high"] = "medium"
    rules_model: str = "claude-opus-5-5"
    rules_effort: Literal["low", "medium", "high"] = "medium"
    max_rule_groups_per_run: int = 6  # bounds Opus calls per article

    worker_poll_seconds: float = 2
    # Most articles the priority gate may auto-queue per UTC day (highest scores first); 0 turns auto-queueing off.
    auto_queue_max_per_day: int = 25
    # A running run with no progress for this long is failed so it can be re-queued (must exceed one LLM call: timeout x (retries + 1)).
    run_stale_after_seconds: int = 1800

    # Workflow builder (workflow_engine/, docs/plans/workflow-builder.md): the most a workflow definition may ask for.
    # Workflow runs are failed as stalled after run_stale_after_seconds without progress, like pipeline runs.
    workflow_max_token_budget: int = 1_000_000
    workflow_max_steps: int = 50
    # The most model turns a skill that calls tools (an agent step) may ask for.
    workflow_max_turns: int = 16
    # Skills name a tier, never a model; these map the tiers to models (worker only, like the pipeline's models).
    workflow_fast_model: str = "claude-haiku-5-5"
    workflow_strong_model: str = "claude-opus-5-5"
    workflow_strong_effort: Literal["low", "medium", "high"] = "medium"
    # The detection catalog the catalog tools search: a JSON list of {id, title, attack: {tactics, techniques},
    # query_language, query, severity}. Defaults to a synthetic one; at enterprise, the organisation's catalog.
    workflow_catalog_path: Path = Path(__file__).parent / "workflows" / "data" / "synthetic-catalog.json"
    # The library assistant (the seeded `assistant` workflow, run by a worker): at most this many messages a day, each
    # bounded by that workflow's token budget. 0 turns it off.
    assistant_max_messages_per_day: int = Field(default=60, ge=0)
    # Data queries (app/workflows/data_queries.py): the most rows one returns, and how long its statement may run.
    data_query_max_rows: int = Field(default=200, ge=1, le=10_000)
    data_query_timeout_seconds: float = Field(default=5, gt=0, le=60)
    # Hunting queries (app/hunting/): the most rows one returns, how long the platform may take, and the longest
    # lookback a saved query may ask for.
    hunting_max_rows: int = Field(default=200, ge=1, le=10_000)
    hunting_timeout_seconds: float = Field(default=60, gt=0, le=600)
    hunting_max_lookback_hours: int = Field(default=720, ge=1, le=8760)
    # Calls sent to every security platform together per UTC day, counted from hunting_query_calls. 0 sends none.
    hunting_max_calls_per_day: int = Field(default=50, ge=0)
    # Defender XDR through Microsoft Graph (app/hunting/defender.py), with an app registration's client credentials
    # (application permissions ThreatHunting.Read.All, SecurityAlert.Read.All for alert reads and
    # CustomDetection.Read.All for detection rule reads). Off unless all three are set; the worker refuses to start with
    # only some. The URLs are origins; locally they point at the fake security API (api/stand_ins/).
    hunting_defender_tenant_id: str | None = None
    hunting_defender_client_id: str | None = None
    hunting_defender_client_secret: SecretStr | None = None
    hunting_defender_graph_url: str = "https://graph.microsoft.com"
    hunting_defender_login_url: str = "https://login.microsoftonline.com"
    # Cortex XSIAM's public API (app/hunting/xsiam.py), with an advanced API key whose role can read alerts and
    # correlation rules and run XQL queries. The URL is the tenant's API origin (https://api-<tenant FQDN>); off unless
    # all three are set, as for Defender XDR.
    hunting_xsiam_url: str | None = None
    hunting_xsiam_api_key_id: str | None = None
    hunting_xsiam_api_key: SecretStr | None = None
    # VirusTotal lookups (app/enrichment/): off unless the key is set, and then only in the worker. The URL is an origin;
    # locally it points at the fake security API (api/stand_ins/). The caps count lookups actually sent (cached,
    # refused and unsent ones don't count), across every worker; a lookup's answer is reused for lookup_cache_hours.
    virustotal_api_key: SecretStr | None = None
    virustotal_url: str = "https://www.virustotal.com"
    virustotal_max_calls_per_day: int = Field(default=400, ge=0)
    virustotal_max_calls_per_minute: int = Field(default=4, ge=1, le=10_000)
    lookup_cache_hours: int = Field(default=24, ge=0, le=24 * 30)
    # Runs a workflow's trigger (new article, schedule) may queue per workflow per UTC day; later fires are recorded as
    # deferred and never retried. 0 turns triggers off.
    workflow_triggered_runs_max_per_day: int = Field(default=10, ge=0)

    # Where `cli sync-rules` writes approved rules: the repo's rules/ when run from api/; at enterprise, a checkout of
    # the rules repo (or a mounted share) in the job that runs the sync. The API and worker never write here.
    rules_dir: Path = Path("../rules")
    # Folders of Sigma rules that generated rules are cross-referenced against (`cli crossref-rules`), comma-separated.
    # Empty means rules_dir (our own approved rules); at enterprise, a checkout of the organisation's ruleset.
    reference_rule_dirs: str = ""
    # Where `cli export-workflows` writes the library (latest skills and workflows as JSON): the repo's workflows/.
    workflows_dir: Path = Path("../workflows")

    # Defender XDR tables the organisation actually collects, comma-separated. A query reading any other table gets a
    # "not in the telemetry inventory" warning in Review. Empty means the seven Device* event tables the KQL prompt uses.
    telemetry_tables: str = ""

    # The organisation's own domain suffixes, comma-separated (corp.example.com, example.local): indicators under them
    # are never sent to a lookup service, like reserved and single-label names (app/enrichment/indicators.py).
    lookup_internal_domains: str = ""

    @field_validator("telemetry_tables")
    @classmethod
    def known_tables(cls, value: str) -> str:
        from app.detection.kql_schema import TABLES  # lazy: pulls in the Kusto backend

        unknown = [name for name in _split(value) if name not in TABLES]
        if unknown:
            raise ValueError(f"not Defender XDR tables: {', '.join(unknown)}")
        return value

    @property
    def telemetry_inventory(self) -> frozenset[str]:
        from app.profiles.compile import KQL_PROMPT_TABLES

        return frozenset(_split(self.telemetry_tables) or KQL_PROMPT_TABLES)

    @field_validator("lookup_internal_domains")
    @classmethod
    def plain_domains(cls, value: str) -> str:
        from app.enrichment.indicators import LABEL, Refused, to_ascii  # lazy: settings load before the app

        for part in _split(value):
            try:
                if not all(LABEL.fullmatch(label) for label in to_ascii(part).split(".")):
                    raise Refused("not a domain")
            except Refused:
                raise ValueError(f"{part!r} is not a domain suffix such as corp.example.com (no scheme, path or "
                                 "wildcard)") from None
        return value

    @property
    def internal_domains(self) -> tuple[str, ...]:
        from app.enrichment.indicators import to_ascii

        return tuple(to_ascii(part) for part in _split(self.lookup_internal_domains))

    @property
    def reference_folders(self) -> list[Path]:
        folders = [Path(part.strip()) for part in self.reference_rule_dirs.split(",") if part.strip()]
        return folders or [self.rules_dir]


def _split(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]
