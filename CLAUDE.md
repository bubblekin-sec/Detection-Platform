# Project context

This personal project is intended to move into an enterprise environment. The deployment target is a React UI served by nginx and a FastAPI backend, each in its own Azure Container App. Check the repository before describing any part of that target as implemented.

Use synthetic examples and developer-controlled dependencies for local work. Introduce SQL, messaging, or an external API when a feature actually needs it. Keep the application and its tests runnable with ordinary project commands.

## Working commands

Use the package manifests, lockfiles, contributor guide, and CI configuration to find the supported commands and their working directories. Once verified, record them here or link to the existing authoritative guide. On an empty repo, record the first working build and test commands as part of the first feature.

Feature plan: [docs/plans/intel-to-detection.md](docs/plans/intel-to-detection.md). Workflow builder plan: [docs/plans/workflow-builder.md](docs/plans/workflow-builder.md); it is ported by cloning this repo, so any change to the engine's interfaces, definition format or `wf_` tables updates "Porting the workflow engine" in the handoff doc in the same commit. Moving to the enterprise: [docs/enterprise-handoff.md](docs/enterprise-handoff.md).

Portable copy of this workflow for VS Code (Claude Code and GitHub Copilot): [agent-kit/README.md](agent-kit/README.md). After changing a skill, agent or rule in `.claude/`, run `py -3 agent-kit/kit.py refresh` (from the repo root) and make the same change in `agent-kit/copilot/` by hand; `refresh --check` exits 1 on drift.

### API (`api/`, Python 3.13, uv)

| Task | Command (run in `api/`) | Status |
| --- | --- | --- |
| Start Postgres (repo root) | `docker compose up -d --wait db` (creates `detection` and `detection_test`) | verified |
| Install deps | `uv sync` | verified |
| Migrate | `uv run alembic upgrade head` | verified |
| Seed sources | `uv run python -m app.cli seed-sources` (idempotent; only adds missing slugs) | verified |
| Fetch feeds | `uv run python -m app.cli fetch --source <slug>` (repeatable) or `--all-active`. Makes real outbound requests; exits 1 if any feed fails | verified |
| Seed profiles | `uv run python -m app.cli seed-profiles` (adds the `detection` profile v1 if missing) | verified |
| Seed workflows | `uv run python -m app.cli seed-workflows` (adds the built-in skills and workflows in `app/workflows/seed/` that are missing; never adds a version to an existing one, so library edits survive deploys: after changing a seeded workflow, `PUT` it to `/api/workflows/{slug}` on existing databases) | verified |
| Evaluate the coverage judge | `uv run python -m app.cli eval-coverage [--case ID ...] [--judge fixed|agent|both]` queues one `coverage-eval` run (`--judge agent`: `coverage-eval-agent`, whose judge is the `judge-coverage-agent` agent step; `both` queues the two and compares them) over `app/workflows/eval/coverage-cases.json`, waits for a worker (`--timeout`, default 1800 s) and prints agreement with the expected verdicts; `--no-wait` only queues, `--run N` scores a finished run (twice, one of each judge, to compare). Spends money: a worker runs it with the configured model | verified for the fixed judge (real key, 2026-12-02: 22 of 22 agreed, 64,934 tokens, about 2 min); `--judge agent`/`both` verified with fakes only |
| Refresh ATT&CK data | Download `enterprise-attack/enterprise-attack.json` from https://github.com/mitre/cti at a pinned commit, then `uv run python -m workflow_engine.attack.build <file> <commit sha>`; update the commit in `THIRD_PARTY_NOTICES.md` | verified |
| Priority report | `uv run python -m app.cli priority-report [--drop TERM]` (scores every stored article with the Huntable-seeded keyword lists; writes nothing) | verified |
| Score articles | `uv run python -m app.cli score-articles [--profile detection] [--missing]` (stores priority scores for the profile's latest version; `--missing` also refreshes scores from an older scorer; never queues runs). API: `POST /api/profiles/{slug}/rescore` | verified |
| Queue runs (batch) | `uv run python -m app.cli queue-runs [--source <slug>] [--min-priority <score>] [--limit 20]` (articles with no successful run yet; `--min-priority` takes the highest scores first) | verified |
| Worker | `uv run python -m app.worker` (polls) or `--once` (drains the queue, then exits). Needs `ANTHROPIC_API_KEY` in `api/.env` (or `LLM_PROVIDER=openai` with `OPENAI_BASE_URL`, `OPENAI_API_KEY` and deployment names in the model settings); `LLM_PROVIDER=offline` runs without a model and fails each stage with an explanation. Nothing processes queued runs (Run detection, auto-queue, `queue-runs`) unless a worker is running; it beats every 10 s from a background thread (database clock), `GET /api/worker` reports it, and the article page says when no worker is running or when a running run's worker stopped. A run records the worker that claimed it: the next worker fails a run whose worker stopped, and `POST /api/runs/{id}/cancel` cancels a queued run or such an orphaned one | verified (real key, 2 runs; force-killed worker shown gone within 30 s) |
| Duplicate rules | `uv run python -m app.cli dedup-rules` recomputes `duplicate_of` for every rule (new rules are flagged when saved). Same log source and detection values with Jaccard ≥ 0.80, or containment with ≥ 3 values and Jaccard ≥ 0.60 (`app/detection/dedup.py`). Flagged, never dropped; rejected rules are never the original | verified |
| Sync rules folder | `uv run python -m app.cli sync-rules [--dir PATH]` writes approved rules into `RULES_DIR` (default `../rules`): Sigma `.yml`, deployable Defender `.kql`, provenance `.meta.json`, and `.platform-manifest.json`. Deterministic; removes only files it wrote; hand edits are conflicts (exit 1, and none of that rule's files are rewritten); a missing folder or an untrustworthy manifest exits 2 before writing; `--without-notes` leaves reviewer notes out. Never commits | verified |
| Cross-reference rules | `uv run python -m app.cli crossref-rules [--dir PATH ...] [--status S] [--json]` reports each rule's closest Sigma rule in `REFERENCE_RULE_DIRS` (default `RULES_DIR`); writes nothing; exits 2 if a folder is missing | verified |
| Tests | `uv run pytest` (needs the compose db; migrates and truncates `detection_test`, exits with code 2 if unreachable). Also runs `workflow_engine/tests`, which rebuild their own `workflow_test` database on Postgres and on SQL Server; the SQL Server half is skipped unless the `mssql` service is up | verified |
| Workflow engine on SQL Server | `docker compose --profile mssql up -d --wait mssql` (repo root, tests only, ~2 GB RAM), then `uv run pytest workflow_engine/tests`. `WORKFLOW_TEST_MSSQL_URL` overrides the server and makes it required | verified |
| Regenerate engine files | `uv run python -m workflow_engine.generate` (JSON Schema and `sql/*.sql`; a test fails when they are stale) | verified |
| New migration | `uv run alembic revision --autogenerate -m "<change>" --rev-id <NNNN>`, then review the generated file | verified |
| Run locally | `uv run uvicorn app.main:app --reload` (http://localhost:8000/api/health, docs at `/docs`) | verified |
| Container image | `docker build -t detection-api .` then `docker run --rm -p 8000:8000 detection-api` | verified (runs as uid 10001) |
| Readiness | `GET /api/ready` (200, or 503 `database: unreachable`); `/api/health` is liveness and never touches the database | verified |

### Compose stack (repo root)

| Task | Command (run in the repo root) | Status |
| --- | --- | --- |
| Whole stack | `docker compose up -d --build`: db, one-shot `migrate` (migrations + both seeds), api (not published), ui at http://127.0.0.1:8080 (`UI_PORT` overrides) | verified |
| Worker (opt-in, spends) | `docker compose --profile worker up -d`. `LLM_PROVIDER`, `ANTHROPIC_API_KEY` and `OPENAI_*` come from `api/.env` only (set `LLM_PROVIDER=offline` there to run without a model). | verified (settings resolved; not started) |
| Smoke test | `bash scripts/compose-smoke.sh` (builds, starts, probes through nginx, recreates the API on a new address; leaves the stack running) | verified |
| Stop | `docker compose --profile worker --profile mssql down` (keeps the database volume; a profile left out leaves its container behind). Then `docker compose up -d --wait db` for local work. | verified |

- The stack shares the `db` service and its data with local `uv run` work. Compose sets `DATABASE_URL` to `db:5432` for its services, overriding `api/.env`.
- The UI image (`ui/Dockerfile`) builds on `node:22-slim` and serves from `nginxinc/nginx-unprivileged` on 8080. `ui/nginx/templates/default.conf.template` is rendered at start with `API_UPSTREAM` (an origin, no path; the container refuses to start otherwise). nginx re-resolves that name every 10 s, so an API restart doesn't need a UI restart.

- `pysigma` is held at `>=1.5,<2` because `pysigma-backend-kusto` 1.x (the Defender XDR converter) requires pySigma 1.x. Move to pySigma 2.x only when the backend supports it, and re-run the tests. Older backends (0.4.x) declare `pysigma>=0.10` but break on 1.x and 2.x, so never leave the backend unpinned.
- Sigma validation lives only in `app/detection/sigma.py`; Defender XDR KQL conversion only in `app/detection/kql.py`.
- The rules folder is written only by `app/rules/sync.py`; reference rulesets are read only by `app/rules/reference.py` (untrusted input: size, alias and symlink limits). Both are files, never the API's or worker's concern.
- `TELEMETRY_TABLES` (validated against the Defender catalog in `app/detection/kql_schema.py`) drives `missing_tables` on every query in rule responses, `tables_not_in_inventory` in `.meta.json`, and the tables offered in the KQL prompt (`prompt_tables` in `app/profiles/compile.py`).
- A rule comes from exactly one run: a pipeline run (`run_id`) or a coverage workflow run (`workflow_run_id`, with the gap's `behaviour`; `ck_detection_rules_one_origin`). Coverage runs draft through `app/workflows/drafts.py` (`DraftSink`; `ReviewQueueSink` writes `pending_review` rules, idempotent on `draft_key`) and validate with the pipeline's `validate_draft` (`app/detection/rules.py`). Drafted rules never change an article's pipeline status or the dashboard funnel.
- Export: `GET /api/rules/export` (`app/rules/export.py`) returns every approved rule as one multi-document Sigma YAML file, each re-validated and keeping its stored id and article reference. A rule that no longer validates is left out and named in a header comment. The YAML file holds Sigma only; `cli sync-rules` also writes each rule's deployable Defender KQL and provenance.
- KQL artifacts follow the profile's `query_strategy` (`app/pipeline/rule_generation.py`): `converted` never calls a model; the default `converted_with_llm_fallback` asks `RULES_MODEL` for KQL only when conversion fails. Model-written KQL is checked against the Defender XDR catalog in `app/detection/kql_schema.py` (unknown tables or columns make the artifact `failed`).
- Settings come from env or `api/.env` (see `api/.env.example`). Use `127.0.0.1`, not `localhost`, in local database URLs: on Windows, `localhost` tries IPv6 first and adds about 5 seconds to every connection.
- The database engine is built only in `app/db.py` `make_engine()`. Tests use the same function.
- `api/workflow_engine/` is the portable workflow engine: it imports only the standard library, pydantic, sqlalchemy and itself (`tests/test_package.py` enforces it), owns the `wf_` tables through its own `EngineBase` metadata, and must keep working on PostgreSQL and SQL Server. This app's tools, routes, caps, identity, runner liveness (backed by `worker_heartbeats`), the engine's `ModelClient` (`app/workflows/model.py`, wrapping `LLMClient`; skills name a tier, `WORKFLOW_FAST_MODEL`/`WORKFLOW_STRONG_MODEL` pick the model) and the catalog (`WORKFLOW_CATALOG_PATH`, synthetic by default) live in `app/workflows/`. Quote matching (`FoldedText`) lives in `workflow_engine/quotes.py` and the pipeline imports it from there. ATT&CK ids are checked against `workflow_engine/attack/`; catalog technique search compares current ids, so rules tagged with revoked ids still match. The worker takes one pipeline run and one workflow run per pass; the API only validates, queues and cancels. Workflow runs share the pipeline's orphan handling (failed by the next worker, cancellable at once when their worker is gone) and `RUN_STALE_AFTER_SECONDS`, but stop on cancel only between steps (and between an agent step's turns, which also beat the run's heartbeat). Agent steps (`workflow_engine/agent.py`) may call only tools registered with `for_agents=True` and listed in the skill's `allowed_tools`; their turns and calls are stored as the step's `trace`.
- Seed sources come from the vendored Huntable list. Its provenance and pinned commit are in `THIRD_PARTY_NOTICES.md`. Never edit the vendored YAML; put corrections in `SEED_FIXES` in `app/sources/seed.py`.
- LLM calls go only through the `LLMClient` interface (`app/llm/client.py`), built only by `app/llm/factory.py` `build_llm_client()`, and only the worker builds one. `LLM_PROVIDER` picks `AnthropicLLMClient` (`anthropic_client.py`), `OpenAILLMClient` (`openai_client.py`, the `openai` SDK, for Azure AI Foundry or any OpenAI v1 endpoint; model settings are then deployment names) or offline; both clients implement `complete_json` and `complete_with_tools`. Tests use `tests/fakes.py` `ScriptedLLM` (or a client over an `httpx2.MockTransport`) and must never call a real model. Per-stage model settings: `RELEVANCE_MODEL` (default `claude-haiku-5-5`), `EXTRACTION_MODEL` and `RULES_MODEL` (default `claude-opus-5-5`).
- Priority gate: new articles are scored at fetch time (`app/pipeline/priority.py`, keyword lists from the profile). Those at or above the profile's `priority.threshold` are auto-queued (`trigger=auto`) up to `AUTO_QUEUE_MAX_PER_DAY` (default 25, 0 = off). Below the threshold, no model is ever called unless someone clicks Run detection.
- Prompts are compiled from profile definitions in `app/profiles/compile.py`. Article text is untrusted: it goes in the user message inside `<article>` tags, and the system prompt says to ignore instructions inside it.
- All outbound HTTP goes through `app/sources/fetch.py` (SSRF guard: public addresses only, re-checked on each redirect, size cap). It is built only by `build_fetcher(settings)`; tests inject `tests/fakes.py` `FakeFetcher` via `create_app(settings, fetcher=...)`. Tests must never reach the network.

### UI (`ui/`, React 19 + Vite 8 + TypeScript 7, npm)

| Task | Command (run in `ui/`) | Status |
| --- | --- | --- |
| Install deps | `npm ci` | verified |
| Tests | `npm test` (vitest + Testing Library, jsdom; `fetch` stubbed via `src/test/fakeApi.ts`) | verified |
| Typecheck | `npm run typecheck` | verified |
| Lint | `npm run lint` (oxlint) | verified |
| Build | `npm run build` (outputs to `dist/`) | verified |
| Dev server | `npm run dev` (http://localhost:5173; proxies `/api` to `http://127.0.0.1:8000`, override with `API_PROXY_TARGET`) | verified |

- The UI calls only the same-origin `/api` path. Never put an API hostname into the bundle. In the container, nginx proxies `/api` to `API_UPSTREAM` with the path unchanged.
- The article page (`src/ArticleReader.tsx`) shows one article's pipeline as Filtering / Extraction / Rules (`?view=`), and rules are reviewed there; Review opens on a by-article queue (`GET /api/rules/by-article`), with `?view=rules` for the flat list. `GET /api/rules?article_id=` lists one article's rules across runs.
- Coverage runs (the `article-coverage` workflow) open at `/workflow-runs/:id` (`src/workflows/`, `?by=technique`); the article page's coverage line starts one and links to the latest. Nothing runs without a worker. Each gap's drafted rule is shown there with its review status; the article's Rules view groups drafted rules under their coverage run.
- The library (`src/workflows/LibraryPage.tsx`, `DefinitionPage.tsx`, `DefinitionEditor.tsx`) is at `/library`: `/library/{workflows|skills}/:slug[/versions/:n]?view=`, `.../edit[?from=N]`, `/library/new/{workflow|skill}`. Only `src/workflows/WorkflowGraph.tsx` imports `@xyflow/react` (loaded lazily); the layout is `graph.ts`. The editor registers a leave guard (`setLeaveGuard` in `src/routes.ts`) that `App.tsx` checks before navigating.
- All API calls go through `src/api.ts`. 4xx responses arrive as `{"detail": {"errors": ["field: message"]}}`; `ApiError.byField()` maps them onto form fields.
