# Enterprise handoff

What changes when the platform moves from this repository to the enterprise environment (Azure Container Apps), and
what stays the same. Its connections (database, model, rules folders, telemetry, upstreams) are pointed at enterprise resources by
settings; the items under "Not built yet" need code. Instructions specific to the enterprise (registries, identities, repositories) are expected at handoff time; this
lists the inputs they need to supply.

## Workloads

| Workload | Image and command | In Azure Container Apps |
| --- | --- | --- |
| ui | `ui/Dockerfile` (nginx, port 8080) | External ingress. `API_UPSTREAM=https://<api-app>.internal.<environment domain>`. Probes on `/healthz`. |
| api | `api/Dockerfile` (uvicorn, port 8000) | Internal ingress. Liveness `/api/health`, readiness `/api/ready`. No model key. |
| worker | same image, `python -m app.worker` | No ingress, min replicas 1 (more are safe). Waits out a database restart or failover of up to 5 minutes, then exits 1 to be restarted. Holds the model key. Without a running worker, queued runs wait (the article page says so). |
| migrate | same image, `alembic upgrade head && python -m app.cli seed-sources && python -m app.cli seed-profiles` | A Container Apps Job run by the deploy pipeline before a new api or worker revision. |
| sync-rules | same image, `python -m app.cli sync-rules --dir <rules checkout>` | A pipeline job (or Container Apps Job) with database access and a checkout of the rules repository. It writes files; committing them is the pipeline's step. |
| export-workflows | same image, `python -m app.cli export-workflows --dir <checkout>` | Optional, like sync-rules: writes the workflow library as JSON files; committing is the pipeline's step. |

Details, probes and nginx notes are in [plans/intel-to-detection.md](plans/intel-to-detection.md) ("Increment 9 notes").

## Settings to supply

All settings are read in `api/app/config.py` (`Settings`), from the environment or `api/.env` locally.

| Setting | Local default | Enterprise value |
| --- | --- | --- |
| `DATABASE_URL` | compose Postgres on 127.0.0.1 | Azure Database for PostgreSQL (version 17), `sslmode=require`, as a secret reference. The migrate job's user needs `CREATEROLE` (the server admin has it): migration 0018 creates the `NOLOGIN` role `data_query_reader` and makes that user a member. If the api or worker connect as a different user, also run `GRANT data_query_reader TO <that user>`, or data queries fail with a message saying so. |
| `LLM_PROVIDER` (worker only) | `anthropic` | `openai` for Azure AI Foundry or another OpenAI-compatible endpoint (`app/llm/openai_client.py`); `offline` runs without a model. |
| `ANTHROPIC_API_KEY` (worker only) | `api/.env` | Key Vault or Container Apps secret reference, when the provider is `anthropic`. |
| `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `OPENAI_REASONING_EFFORT` (worker only) | unset | With `LLM_PROVIDER=openai`: the endpoint's v1 base URL (for Foundry, `https://<resource>.openai.azure.com/openai/v1/`), the key as a secret reference, and `false` if the deployments reject `reasoning_effort`. API keys only: Entra ID (managed identity) authentication is not built. |
| `RELEVANCE_MODEL`, `EXTRACTION_MODEL`, `RULES_MODEL` | Haiku 5.5, Opus 5.5, Opus 5.5 | Whatever the enterprise approves; with `openai`, the deployment names (the worker refuses to start with Claude names there). |
| `RULES_DIR` | `../rules` (this repo's `rules/`) | A checkout of the enterprise rules repository, in the sync job. |
| `REFERENCE_RULE_DIRS` | empty, meaning `RULES_DIR` (our own approved rules) | Comma-separated checkouts of the organisation's existing Sigma rulesets, in the job that runs `crossref-rules`. |
| `TELEMETRY_TABLES` | empty, meaning the seven Device* event tables | The Defender XDR tables the organisation actually collects, on the api, the worker and the sync-rules job (so `.meta.json` agrees with Review). Unknown names fail at startup. |
| `API_UPSTREAM` (ui) | `http://api:8000` in compose | The api app's internal https FQDN. |
| `AUTO_QUEUE_MAX_PER_DAY` | 25 | The daily cap on automatically queued runs (0 turns automatic runs off). |
| `WORKFLOW_TRIGGERED_RUNS_MAX_PER_DAY` | 10 | Runs a workflow's trigger (new article, schedule) may queue a day, per workflow (0 turns triggers off). |
| `DATA_QUERY_MAX_ROWS`, `DATA_QUERY_TIMEOUT_SECONDS` | 200, 5 | The most rows one data query returns and its statement timeout (worker and api alike). |
| `HUNTING_MAX_ROWS`, `HUNTING_TIMEOUT_SECONDS`, `HUNTING_MAX_LOOKBACK_HOURS` | 200, 60, 720 | The most rows one saved hunting query returns, how long the security platform may take, and the longest lookback a query may ask for; the platform read tools (`defender_alerts`, `defender_detection_rules`, `xsiam_alerts`, `xsiam_detection_rules`) are held to the same row cap, and the alert reads to the same lookback. Give the api and the worker the same values: the api checks and explains a save with its own (the row cap is part of the text a reviewer approves), and the worker applies its own when it builds the tool, so a saved query over the worker's lookback cap is not sent until it is saved again. Keep the timeout below `RUN_STALE_AFTER_SECONDS`, and twice the timeout for hunting: each wait for the platform is bounded by what remains of it, so a slow answer can take up to about twice as long. |
| `HUNTING_MAX_CALLS_PER_DAY` | 50 | Calls to all security platforms together per UTC day, hunting queries and platform reads (`defender_alerts`, `defender_detection_rules`, `xsiam_alerts`, `xsiam_detection_rules`) alike, counted in `hunting_query_calls` (0 sends none). A call the platform throttled or refused counts; one whose sign-in failed doesn't (`not_sent`). Give the api the same value: "What saving approves" quotes it. |
| `HUNTING_DEFENDER_TENANT_ID`, `HUNTING_DEFENDER_CLIENT_ID`, `HUNTING_DEFENDER_CLIENT_SECRET` (worker only) | unset (hunting off) | An Entra app registration with the `ThreatHunting.Read.All` application permission (and `SecurityAlert.Read.All` for alert reads, `CustomDetection.Read.All` for detection rule reads) and admin consent; the secret as a Container Apps secret reference. All three or none: the worker refuses to start with some. Managed identity is the preference and is not built (it would replace the client-credentials token request in `app/hunting/defender.py`). |
| `HUNTING_DEFENDER_GRAPH_URL`, `HUNTING_DEFENDER_LOGIN_URL` (worker only) | `https://graph.microsoft.com`, `https://login.microsoftonline.com` | Leave them, or the sovereign cloud's hosts. Origins only; http only to this machine or a single-label service name (the fake security API in local work). The worker's egress must allow both hosts. |
| `HUNTING_XSIAM_URL`, `HUNTING_XSIAM_API_KEY_ID`, `HUNTING_XSIAM_API_KEY` (worker only) | unset (XSIAM off) | The tenant's API origin (`https://api-<tenant FQDN>`, from the XSIAM console's API keys page) and an **advanced** API key with a role that can only read alerts and correlation rules and run XQL queries; the key as a Container Apps secret reference. All three or none: the worker refuses to start with some. The worker signs each request with the key and its clock (`app/hunting/xsiam.py`), so the container's clock must be right; the worker needs outbound HTTPS to that host. |
| `VIRUSTOTAL_API_KEY` (worker only) | unset (lookups off) | A VirusTotal key, held as a Container Apps secret reference to Key Vault. As I understand VirusTotal's terms (verify on its site), the public API is for non-commercial use, so the enterprise needs a premium (Google Threat Intelligence) key. Never logged or stored: errors name only the status and VirusTotal's error code. |
| `VIRUSTOTAL_URL` (worker only) | `https://www.virustotal.com` | Leave it. An origin only; the worker refuses to start with a path or plain http to anything but this machine or a single-label service name. |
| `VIRUSTOTAL_MAX_CALLS_PER_DAY`, `VIRUSTOTAL_MAX_CALLS_PER_MINUTE` | 400, 4 | The key's quota, a little under it (the public API's is believed to be 500 a day and 4 a minute, unverified). Counted across every worker in `lookup_calls`; a lookup waits up to 90 s for the minute. Give the api the same values: the tool's description quotes them. |
| `LOOKUP_CACHE_HOURS` | 24 | How long a lookup's answer is reused (0: never). |
| `LOOKUP_INTERNAL_DOMAINS` | empty | The organisation's own domain suffixes, comma-separated: indicators under them are never sent. Set before wiring alert-derived indicators to lookups. |
| `WORKFLOWS_DIR` | `../workflows` | A checkout of wherever the workflow library is kept in git, in the job that runs `export-workflows`. |

## Cross-referencing against existing rules and telemetry

Generated rules are checked against what the organisation already has, in three places:

1. **Existing rulesets.** `uv run python -m app.cli crossref-rules [--dir <ruleset> ...] [--status approved] [--json]`
   reports, for each platform rule, the closest rule in the reference folders (same log source and near-identical
   detection values; the same thresholds as duplicate detection). It writes nothing. Point `REFERENCE_RULE_DIRS` at the
   enterprise ruleset checkout. Reference files are treated as untrusted: only `*.yml`/`*.yaml`, at most 64 KB each,
   no YAML aliases, no symlinks out of the folder, no dot-directories.
   - The matcher reads **Sigma**. If the enterprise ruleset is Defender custom detections (KQL) or Sentinel analytics
     rules, it needs a converter to Sigma-like fingerprints first; that is not built yet.
   - A reference rule with the same Sigma `id` as a platform rule is treated as that rule's own exported file and
     never reported as a match. An enterprise copy kept under the same id but modified is therefore not reported.
   - It exits 2 when a reference folder is missing, so "no overlap" never comes from reading nothing.
   - Logsources must match exactly (`category`, `product`, `service`); rulesets using other conventions (for example
     `service: sysmon`) won't match until they are normalised.
2. **Rules generated earlier in the platform.** New rules are flagged as likely duplicates when saved
   (`duplicate_of`); `cli dedup-rules` recomputes everything.
3. **Available telemetry.** Each Defender query lists the tables it reads that are not in `TELEMETRY_TABLES` (Review
   shows "Not collected"), the rules folder's `.meta.json` records them as `tables_not_in_inventory`, and the model is
   only offered the inventory's tables when it writes KQL. Columns and ActionTypes are not inventoried yet.

## Rules repository

`cli sync-rules` writes each approved rule as `<product>/<category>/<title>-<id8>.yml` (Sigma, exactly as exported),
`.kql` (the deployable Defender query) and `.meta.json` (provenance), plus `.platform-manifest.json`. It is deterministic,
removes only files it wrote, and reports hand edits as conflicts (exit code 1) instead of overwriting them; a missing
folder or an untrustworthy manifest (for example a merge conflict) stops it before it writes anything (exit code 2). See
[rules/README.md](../rules/README.md). Nothing is pushed by the platform; there is no GitHub token in the app.

`.meta.json` includes the reviewer's note. Use `sync-rules --without-notes` for a repository with wider visibility.

## Not built yet (decide at handoff)

- Connecting lookups to VirusTotal. `virustotal_lookup` and `select_indicators` (`api/app/enrichment/`, assistant
  authoring increment 8) are built and tested only against the fake security API (`api/stand_ins/virustotal_data.py`).
  To check with a real key: the attribute names the summary reads (`last_analysis_stats`, `popular_threat_classification`,
  `registrar`, `creation_date`, `categories`, `asn`, `as_owner`, `country`), the error body and codes (and whether a 429
  sends `Retry-After`; a 429 is not retried), that the day's quota resets at 00:00 UTC as the cap assumes, and that a
  `GET /api/v3/urls/{id}` never submits the URL. Egress: from the worker app only, to `www.virustotal.com:443`, allowed
  by FQDN on the firewall; httpx honours `HTTPS_PROXY`, and a TLS-inspecting proxy needs its CA (`SSL_CERT_FILE`),
  unverified, as for the hunting clients. `lookup_calls` counts under a PostgreSQL advisory lock, like
  `hunting_query_calls`: a host on Azure SQL needs `sp_getapplock` or a locked row instead. Indicators are mostly from
  public articles; set `LOOKUP_INTERNAL_DOMAINS` before wiring any from alerts. Also to check: the link the output
  gives (`/gui/url/<base64 id>` for a URL; VirusTotal's site may expect the URL's SHA-256). A URL's query string is sent
  as part of the indicator (its fragment is dropped); decide whether signed URLs need a rule. Lookups wait for the
  minute's quota inside the worker's single loop (about 5 minutes for 20 at 4 a minute), holding up pipeline runs,
  other workflow runs and assistant replies: with a premium quota raise `VIRUSTOTAL_MAX_CALLS_PER_MINUTE`, or run more
  than one worker replica (the caps are shared through the database).

- Authentication (Entra ID) and per-user review attribution.
- Pushing rules to a repository or SIEM, or opening pull requests.
- Scheduled feed fetching (a Container Apps Job running `cli fetch --all-active` would do it).
- KQL syntax validation against a live Defender tenant.
- Connecting hunting queries to a tenant. Saved hunting queries (`api/app/hunting/`, `hunting_query_versions`,
  `/api/hunting-queries`) are checked, saved, explained and served to workflows as tools, and the worker's Defender
  XDR client (`app/hunting/defender.py`, Graph `runHuntingQuery` and `alerts_v2` with client credentials) is built and tested only
  against the fake security API in `api/stand_ins/` (assistant authoring decision 19); with no `HUNTING_DEFENDER_*`
  settings a step that calls one fails with "Hunting is not configured". Every call is recorded in
  `hunting_query_calls`. To check on the tenant (decision 30), none of which the fake can show: the request shape
  (`{"Query", "Timespan": "PT24H"}`; Microsoft's examples show both column casings in `results`), the error bodies
  and `Retry-After` on 429, whether the app's quota is the per-tenant 45 calls a minute and 15-minute CPU cycle the
  older API documents, how long Graph lets a query run (the older API stops at three minutes, above the
  60-second default `HUNTING_TIMEOUT_SECONDS`), and whether `workspaceId` must be sent where Sentinel is
  connected. Before any client is configured, put
  `PUT /api/hunting-queries/{name}` behind sign-in with its own role: that save is the approval that lets a workflow
  run the text against the tenant, and no route is authenticated yet. Run the corpus in
  `api/tests/fixtures/hunting/` on the tenant first: every `accepted/` query should parse there, and the lexical
  checks in `app/hunting/kql_check.py` have never been compared with what Defender itself refuses. Locally every
  accepted query (but one, which calls Defender's own `FileProfile`) runs on the Kusto emulator over synthetic tables
  and matches a hand-counted result (`tests/test_hunting_emulator.py`), which shows the KQL is valid Kusto and means
  what it says; it doesn't show Defender's dialect limits, its functions, the real column types (the synthetic
  tables type columns by name, from memory of the schema pages) or how its Timespan interacts with a query's own
  time filter.
- Hunting query inputs on a tenant (assistant authoring 7.7). A saved Defender query may take typed inputs, which a
  workflow step passes, possibly wired from a model's output; each value is written only as a `let` literal ahead of
  the reviewed text (`app/hunting/inputs.py`: a verbatim string `@"…"` with `"` doubled, `long(N)`, `true`/`false`,
  and a list as `pack_array(...)` of those). The Kusto emulator shows Kusto reads them back unchanged, hostile
  strings included, and that `in` / `in~` match a list; Defender's dialect is unchecked. To check on the tenant: that
  `runHuntingQuery` accepts `let` lines ahead of the query, verbatim strings with doubled quotes, `long(...)`, and
  `pack_array(...)` with up to 100 arguments matched with `in` / `in~`; Defender's limit on a query's length once
  the lines are added (the text up to 8,000 characters, plus at most 21,000 characters of `let` lines,
  `MAX_INPUT_CHARS`); that non-ASCII values come through Graph's JSON body unchanged; and the message Defender gives
  for a lowercase name the query uses but doesn't declare (the checks can't tell one from a built-in, so it fails
  there as a counted call). The values each call used are kept in `hunting_query_calls.request` and in the run's
  output: host and user names, and strings a model chose. Saving a query that takes inputs approves every value a
  caller may pass within its types and bounds, so the enterprise's save route needs the same sign-in and role as any
  hunting query save.
- Reading alerts from a tenant. The `defender_alerts` workflow tool (`app/hunting/reads.py`, `DefenderClient.list_alerts`,
  `GET /v1.0/security/alerts_v2`) needs the `SecurityAlert.Read.All` application permission besides
  `ThreatHunting.Read.All`; it is tested only against the fake. Its calls share `HUNTING_MAX_CALLS_PER_DAY` with
  hunting queries; a schedule reading alerts often can use up the day's calls before a hunting query runs. To check on the tenant: that `$filter` takes `createdDateTime ge` with `or` groups of `status` and
  `severity`, the largest `$top`, which alerts come back when there are more than `$top` (no `$orderby` is
  documented, so the client sorts what it gets), the status values in use, whether `detectorId` is filled, and that Graph takes the query string as httpx encodes it
  (`%24filter`, spaces as `+`), which the tests read back decoded.
- Reading XSIAM alerts from a tenant. The `xsiam_alerts` workflow tool (`app/hunting/xsiam.py`, `XsiamClient`) POSTs
  to `/public_api/v2/alerts/get_alerts_multi_events` with an advanced API key, tested only against the fake. Palo
  Alto's authentication page was read (the headers and the hash match it); the v2 alerts reference could not be, so
  check on the tenant: the request body (`request_data.filters` with `creation_time` `gte` in milliseconds and
  `severity` `in`, `search_from`/`search_to` up to 100, `sort` on `creation_time`), the severity values (the client
  allows informational to critical), the reply (`reply.total_count` and `reply.alerts`), the alert properties the
  tool reads (`alert_id`, `name`, `severity`, `resolution_status`, `case_id`, `category`, `source`, `description`,
  `host_name`, `mitre_technique_id_and_name`, `detection_timestamp`), the error shape (`reply.err_code`/`err_msg`)
  and status codes, whether the API rate-limits with 429, and whether `creation_time` (which the read filters and
  sorts on) and `detection_timestamp` (which the tool reports as `detected_at`) can differ. No status filter is
  offered until XSIAM's status values are known.
- Running XQL hunting queries on XSIAM (in progress, assistant authoring increment 7.6). The lexical check
  (`app/hunting/xql_check.py`) and its field catalog (`app/hunting/xql_catalog.py`, `xdr_data` only) are written from
  memory and from Palo Alto's XSOAR module, not from XQL's reference, and nothing here runs XQL: a query that passes
  may still be wrong. Run the corpus in `api/tests/fixtures/hunting/xsiam/` on the tenant first: every `accepted/`
  query should run, and any `refused/` query XSIAM would run is a check to keep only if its reason holds. To check:
  XQL's comments, quoting and escapes (whether triple-quoted or raw strings exist, and whether `""` inside a string is
  an escaped quote: the check refuses two strings side by side), whether stage names are case-insensitive, the stage
  list, whether `dataset` and `union` take a comma list or a name in parentheses, the `xdr_data` field names, and the
  datasets the enterprise queries (each needs its fields in the catalog). The client (`XsiamClient.run`) follows
  Palo Alto's XSOAR module (CoreXQLApiModule at commit 1dc52e5) and is tested only on a mock transport. To check on the
  tenant: `POST /public_api/v1/xql/start_xql_query` with `timeframe.relativeTime` in milliseconds (and its largest
  value) answering `{"reply": "<query id>"}`; `get_query_results` with `pending_flag: true` and `format: "json"`, its
  `status` values, whether it pages rows by default, whether `number_of_results` is the total, and the 1,000-result
  stream threshold; the shapes of `FAIL` and of HTTP errors, and the status of "reached max allowed amount of parallel
  running queries"; whether 429 is used; what `query_cost` and `remaining_quota` mean, and whether a query left running
  at our deadline (`HUNTING_TIMEOUT_SECONDS`) keeps costing; whether `| limit` works after `comp` and `fields`, and
  whether rows keep their columns' order; and the role permission that runs XQL. A run is one call against
  `HUNTING_MAX_CALLS_PER_DAY`, however many polls it takes. A poll that fails (a 429 included) is not retried: the
  step fails, saying the query was started and may still be running.
- Reading XSIAM correlation rules from a tenant. The `xsiam_detection_rules` workflow tool
  (`XsiamClient.list_detection_rules`) POSTs to `/public_api/v1/correlations/get` with the same key, tested only
  against the fake. The request and the rule properties come from Palo Alto's XSOAR integration (`demisto/content`,
  `Packs/CortexXDR/Integrations/CortexXDRIR` at commit 74d3abf, 2026-11-04); the API reference page could not be read.
  Each rule's XQL, cut at 10,000 characters, is stored in the workflow run's output, as Defender's KQL is. To check on
  the tenant: the body (`request_data` with an empty `filters`, `search_from` 0, `search_to` one more than the limit
  and at most 100, `extended_view` false), whether more than 100 may be asked for, whether the answer is top-level
  `objects` and `objects_count` as the integration's tests mock it (the client also accepts them under `reply`),
  whether `objects_count` is the tenant's total (at a limit of 100 the client says `truncated` only from it) or the
  page's, the order rules come in (none is asked for), the properties
  the tool reads (`rule_id`, `name`, `description`, `is_enabled`, `severity` as `SEV_040_HIGH`, `execution_mode`,
  `simple_schedule`, `search_window`, `action`, `dataset`, `alert_name`, `alert_category`, `mitre_defs` as
  `{"TA… - Name": ["T… - Name"]}`, `xql_query`), and the role permission that reads them. BIOC rules
  (`/public_api/v1/bioc/get`) are not read.
- Reading custom detection rules from a tenant. The `defender_detection_rules` workflow tool
  (`DefenderClient.list_detection_rules`) calls Graph's beta `GET /beta/security/rules/detectionRules`, the only beta
  call in the app (accepted by the owner; Microsoft may change it), and needs `CustomDetection.Read.All`. Each rule's
  KQL, cut at 10,000 characters, is stored in the workflow run's output: the tenant's detection logic sits in this
  database. To check on the tenant: the field names (the client reads `status`, `schedule.frequency`,
  `queryCondition.queryText` and `detectionAction.alertTemplate` with its `tactics`; `isEnabled`, `detectorId` and
  `lastRunDetails` were deprecated for removal on 2026-10-01), whether `$orderby=lastModifiedDateTime desc` and `$top` are honoured together (the client asks for the newest N), whether paging is used, and whether
  an alert's `detectorId` is the `id` of the custom rule that raised it (the synthetic data assumes so).
- A Container Apps–native model provider (e.g. Azure OpenAI) behind `LLMClient`.

## Porting the workflow engine

This section is for whoever (a person or a coding agent) merges the workflow builder into the existing enterprise
platform from a clone of this repository. It is a different kind of move from the rest of this document: the sections
above deploy this whole application to Azure Container Apps, while the workflow builder is lifted into a codebase that
already exists. Design and slice status are in [plans/workflow-builder.md](plans/workflow-builder.md).

**Status (2026-12-04): all nine slices.** Workflows of tool, skill (model), agent (model with tools) and `for_each`
steps, with `when` conditions, can be defined, validated, versioned, run, cancelled, inspected and re-run from their
failed steps through the API. The same workflows run on Anthropic or an OpenAI-compatible endpoint such as Azure AI
Foundry (`LLM_PROVIDER`); the OpenAI-compatible path is tested against hand-written responses in the API's shape,
not yet against a real deployment. The seeded `article-behaviours` workflow extracts an article's detectable behaviours with verified
quotes and checked ATT&CK ids; `article-coverage` also judges each behaviour against the detection catalog, reports
coverage by behaviour and by technique, and drafts a Sigma rule (with its Defender KQL) for each gap, pending in
Review. The UI has a coverage run page (`ui/src/workflows/`), started from the article page, showing each gap's
draft and, for an agent judge, its tool calls; and a library (`/library`) that lists workflows and skills, draws a
workflow as a read-only graph, keeps every version viewable and runnable, and edits definitions as JSON with problems
placed on their lines. A workflow is also edited on a canvas over the same document: steps added at insertion slots,
moved by dragging or from the keyboard, and wired with a per-input source picker read from the tools' and skills'
schemas (`GET /api/tools`), with a Check that validates without saving (`POST /api/workflows/{slug}/validate`). A library assistant (`/library/assistant`) drafts workflows and skills on request with the
engine's assistant tool set; a draft is never runnable and becomes a version only when a person saves it in the
editor. A workflow can also be started by a trigger: each new article that passes the priority gate, or a schedule
of one or more UTC times a day on chosen days (every day, weekdays, any days), capped per workflow per day (`wf_trigger_fires` makes each fire happen once); the canvas sets the
trigger and run pages say what queued a run. `cli export-workflows` writes the library to files for git, modelled
on `sync-rules`. The step-by-step instructions are in
[api/workflow_engine/PORTING.md](../api/workflow_engine/PORTING.md), which travels with the folder.

Definition format change (2026-12-08): a skill may list at most 16 `allowed_tools`, up from 10 (`SkillDefinition` in
`definitions.py` and the generated `schema/skill-v1.schema.json`), because the library assistant now also drafts
hunting queries (`list_hunting_catalog`, `draft_hunting_query`, 11 tools in all). Existing skills stay valid.

Definition format change (2026-12-09): a schedule trigger's `daily_at` may be a list of up to 24 UTC times, and an
optional `days` list (`mon` … `sun`) limits the days it runs (`ScheduleTrigger` in `definitions.py`, the generated
`schema/workflow-v1.schema.json`, and `fire_due_schedules`). A schedule with one time and no days is stored and fires
exactly as before, with the same fire key; one with several times fires once per time (`schedule:<date>T<HH:MM>`).
No table changes. `Caps.max_triggered_runs_per_day` (new, optional) refuses a schedule with more times than the
per-workflow daily cap. Times are UTC only: a `timezone` field can be added later without breaking documents.

Assistant in the editor (2026-12-10): the canvas has an Assistant panel that sends the open workflow with each message
(`editing` in `POST /api/assistant/messages`, an optional input of the assistant workflow and skill). A host with its own
chatbot can do the same: pass the document as JSON text, and treat the draft `save_draft` stores as a proposed change.

Table change (2026-12-10): `wf_definitions` gains `archived_at` and `archived_by`, both nullable (migration 0025, and
PORTING.md step 2 for the statements), so workflows and skills can be archived and restored.

Import (2026-12-10): `cli import-workflows` loads an exported folder into a library (`workflow_engine/importing.py`), so
the definitions in `workflows/` can be carried to the enterprise database: preview, then `--save`. Leave out the
workflows whose triggers shouldn't start there by naming the slugs to take.

Validation change (2026-12-10): saving a workflow compares each step's input with what feeds it down to the fields of
objects in lists, not only its outer type (`_misfits` in `validation.py`). The format is unchanged, but a saved workflow
whose nested fields never fitted is now refused when it is saved again or a run of it is queued; triggered runs are
skipped with the reason.

Step inputs (2026-12-11): `workflow_engine/step_inputs.py` adds `step_input`, which works out what a step of a run was
given and what its `when` compared from the run's pinned version, its input and the stored outputs. No table, format or
runner behaviour changed. The host route is `GET /api/workflow-runs/{id}/steps/{step_id}/input?item_key=` (PORTING.md
step 7), read by the run page's steps (`ui/src/workflows/RunSteps.tsx`). It returns earlier steps' outputs, an article's
text or a hunting query's rows among them, so it needs the same access rule as the run route.

### What to copy and what to rewrite

| Path | Action |
| --- | --- |
| `api/workflow_engine/` | Copy unchanged. It imports nothing from `api/app/`. If a change seems necessary, the need belongs in an adapter. |
| `api/app/workflows/` | Read as worked examples, then write the enterprise equivalents. These are this repository's adapters, tools and routes. `drafts.py` (gap drafting) also uses `api/app/detection/` (`rules.py`, `sigma.py`, `kql.py`, `kql_schema.py`, `lint.py`), `app/rules/duplicates.py`, `app/pipeline/rule_generation.py` (`converted_query`, `rule_level`, `sigma_digest`) and `app/models.py` (`Article`, `DetectionRule`): the enterprise's own rule validation, conversion and storage replace them. |
| `ui/src/workflows/` | Copy, then adapt API calls, routing and styling to the enterprise frontend. It also uses `ui/src/api.ts` (the workflow-run and definition calls and types, `ApiError.byField`, and `listRules` for each draft's review status), `ui/src/labels.ts` (`RULE_STATUS_LABELS`), `ui/src/routes.ts` (`followLink`, `reveal`, `definitionHref`, and the leave guard `setLeaveGuard`/`mayLeave` that `App.tsx` checks before navigating), `ui/src/format.ts` (`formatDate`, `formatNumber`, `plural`), `ui/src/articleRun.ts` (`useWorkerStatus`), `ui/src/RunSections.tsx` (`WorkerBanners`, `NoWorker`), and the `.verdict-*`, `.coverage-*`, `.behaviour-*`, `.run-step*`, `.run-items`, `.step-node.run-*`, `.step-node.is-stale`, `.canvas-run*`, `.save-confirm`, `.library-*`, `.step-*`, `.editor-*`, `.problems*`, `.problem-links`, `.assistant-*`, `.draft-row`, `.canvas-*`, `.source-*`, `.inspector-*` and `.add-step-*` styles and `--partial` tokens in `ui/src/index.css`. The graph uses `@xyflow/react` (MIT), imported only by `WorkflowGraph.tsx` and loaded lazily; the canvas is that file's `editing` mode, and `WorkflowCanvas.tsx`, `StepInspector.tsx`, `canvasEdit.ts` and `schemaFields.ts` don't import it. The canvas also needs `App.tsx`'s `stays` navigation option (a view switch that keeps the editor and its unsaved edit). `fixtures/` is a copy of a seeded workflow for the UI tests. |
| Everything else | Not part of this feature. |

### Adapters to write

The engine reaches its host only through the seams below, each described in `PORTING.md`.

| Seam | Enterprise implementation | Status |
| --- | --- | --- |
| Tool registry | Register the enterprise's tools (`ToolRegistry`); see `api/app/workflows/tools.py`. The engine reads it only through `get` and iteration, so a subclass can serve tools from a database, as `SavedQueryRegistry` (`api/app/workflows/saved_queries.py`) does for saved data queries. | built (slice 1; saved queries in assistant authoring 6.3) |
| Identity | Pass the signed-in user as `author` and `started_by` strings. | built (slice 1) |
| Runner liveness | Optional `runner_id -> bool`, so a dead runner's run is failed or cancelled at once. | built (slice 1) |
| `ModelClient` | Calls the Foundry endpoint with structured output (`complete_json`) and, for agent steps, tool calling (`call_tools`). Maps the tiers `fast` and `strong` to deployed model names; see `api/app/workflows/model.py`, which wraps this repository's `LLMClient` (`app/llm/openai_client.py` speaks to Foundry's OpenAI v1 endpoint). | built (slices 2 and 6) |
| Detection catalog | `load_json_catalog` with a `map_entry` that maps each enterprise entry to `id`, `title`, `attack.tactics`, `attack.techniques`, `query_language` (`kql` or `xql`), `query`, `severity`. Technique search compares current ATT&CK ids, so rules tagged with since-renumbered ids still match. | built (slice 2) |
| Built-in skills and workflows | Copy `api/app/workflows/seed/` and `seed.py` (`extract-behaviours`, `article-behaviours`, `judge-coverage`, `judge-coverage-agent`, `draft-sigma-rule`, `article-coverage`). They need a `get_article` tool, and `article-coverage` the drafting tools below. | built (slices 2 to 4 and 6) |
| Coverage evaluation | `api/app/workflows/evaluation.py` and `eval/coverage-cases.json`: expected verdicts for the judge on the synthetic catalog. Write cases for the enterprise catalog the same way before trusting the judge there. `--judge both` compares the fixed judge with the agent judge. | built (slices 3 and 6) |
| `DraftSink` | A host interface, not the engine's (`api/app/workflows/drafts.py`): `submit(draft)` sends a drafted rule, with its run and behaviour, to wherever new rules are reviewed, and `find(key)` returns one sent before. Idempotent on the draft's key; it must never approve or deploy. Here it is the review queue (`ReviewQueueSink`). PORTING.md "Drafting rules" explains the tools around it. | built (slice 4) |
| Triggers | Schedules: call `workflow_engine.triggers.fire_due_schedules` regularly from whatever runs the runner (here every worker pass, `api/app/worker.py`). New articles: call `fire_trigger` for each `new_article` workflow where enterprise articles arrive, for those that should start work (here `api/app/workflows/triggers.py`, called from feed ingest for articles at or above a priority threshold, after the pipeline's own gate). Cap with `WORKFLOW_TRIGGERED_RUNS_MAX_PER_DAY`. PORTING.md "Triggers and export". | built (slice 9) |
| Library export | `workflow_engine.export.export_definitions` into a checkout of wherever definitions are kept in git; here `cli export-workflows` into `WORKFLOWS_DIR`. Committing is a person's or pipeline's step. | built (slice 9) |
| Assistant tool set | Register `assistant_tool_specs()` with the existing assistant and call the functions in `workflow_engine/assistant_tools.py` with an `AssistantContext` per request (the signed-in user as `author`). It can read the library, validate and save drafts (`wf_drafts`), propose a run of a saved workflow for a person to start with one click (`propose_run`: a `run_request` row; the host's `run_refusal` decides which workflows it won't offer, here those reaching a security platform's tenant, `app/workflows/run_proposals.py`; the transcript's Start run button is `ui/src/workflows/RunProposal.tsx`) and file a request for a missing tool (`request_tool`: a `tool_request` row in `wf_drafts` holding a specification a developer implements in code, shown read-only at `ui/src/workflows/ToolRequestPage.tsx`), never run, version or register anything. The enterprise editor then opens a draft and saves it as a version; this repository's `api/app/workflows/assistant.py` (routes) and `assistant_cap.py` (daily cap) and `ui/src/workflows/AssistantPage.tsx` and `DefinitionEditor.tsx` (`?draft=`) are the worked example, where the assistant is itself a workflow run on the worker (`register_assistant_tools`, seeded `assistant` skill and workflow). An edit draft has no diff against its base version yet; the editor links to that version. A workflow draft can be checked against the same author's skill drafts (`skill_drafts` on `validate_definition` and `save_draft`), so a skill and the workflow that uses it come from one exchange; the person saves the skill first, and the editor says so (`DraftBanner.tsx`). This repository adds two host tools to its assistant (`app/workflows/query_drafts.py`: `list_datasets`, and `draft_data_query`, which stores a `data_query` row in `wf_drafts`, a kind the engine stores and never reads) and opens those drafts in its data query editor; a port carries them only with data queries. It adds two more for hunting queries (`app/workflows/hunting_drafts.py`: `list_hunting_catalog`, and `draft_hunting_query`, which stores a `hunting_query` row), opened in its hunting query editor; a port carries them only with hunting queries. PORTING.md "Assistant tools". | built (slice 7; data query drafts in assistant authoring 6.6, hunting query drafts in 7.9, skill drafts for a workflow in increment 4, run proposals in increment 9) |
| A person's decision | A host tool, not the engine's (`api/app/workflows/reviews.py`, `request_review`, `for_agents=False`): a workflow's last step files a review request (title, question, evidence wired from an earlier step) and the run finishes; a person approves or rejects it once, with a note, and it records who and when (`decided_by` is the signed-in user; here `LOCAL_IDENTITY`). One request per re-run chain, step, subject and SHA-256 of the cleaned title, question and sorted-key JSON evidence. Migration 0027 backfills hashes and retains historical links. Stop old workers and API before migrating. The host session factory links copied requests during the same flush as the reused step. Register review tools with the runner session factory when porting. Downgrade refuses multiple distinct snapshots for one old key. Host tables `review_requests` and `review_request_runs` (migration `0026_review_requests.py`, PostgreSQL's `ON CONFLICT` for the idempotent insert: write the enterprise database's equivalent). Routes in `review_router.py`; the run page's panel is `ui/src/workflows/DecisionPanel.tsx`. A run that pauses until a decision is a later engine change (agentic workbench Q1). | built (agentic workbench increment 3) |
| What a tool touches | Host only (`api/app/workflows/tool_kinds.py`): each registered tool's `kind` and `access` (works on its input, reads this platform, reads the tenant, sends to an outside service, writes a draft, asks a person), derived from the saved query kinds, `PLATFORM_READ_TOOLS`, `LOOKUP_TOOLS` and a table of code tools that a test keeps complete. Served on `GET /api/tools` and `GET /api/tools/{name}`; the canvas, Components, the library and the tool page show it. An enterprise tool added to the registry needs its access entry. It describes what the code does; it enforces nothing. | built (agentic workbench increment 4) |

### Database

The engine owns six tables prefixed `wf_` and depends on no others. It is tested on PostgreSQL and SQL Server, so it
runs on Azure SQL. Use the Alembic migrations (`api/migrations/versions/0011_workflow_engine_tables.py`,
`0012_workflow_skill_pins_and_step_model.py`, `0013_workflow_reruns.py`, `0015_workflow_step_trace.py`,
`0016_workflow_drafts.py`, `0017_workflow_trigger_fires.py` and `0025_archived_definitions.py`) if the enterprise backend uses Alembic, otherwise
`api/workflow_engine/sql/mssql.sql` (PORTING.md step 2 covers a database created from an earlier script).
`0014_rule_drafts_from_workflow_runs.py` is this application's, not the engine's: it lets a `detection_rules` row come
from a workflow run instead of a pipeline run (`workflow_run_id`, `behaviour`, `draft_key`). The enterprise stores
drafts in its own review path instead.

Settings this repository adds for the engine: `WORKFLOW_MAX_TOKEN_BUDGET`, `WORKFLOW_MAX_STEPS` and
`WORKFLOW_MAX_TURNS` (platform maximums a definition may ask for; `WORKFLOW_MAX_TURNS` defaults to 16 because the seeded `assistant` skill asks for 16 turns, so a lower cap needs that skill's `limits.max_turns` lowered to match), `WORKFLOW_FAST_MODEL`, `WORKFLOW_STRONG_MODEL` and `WORKFLOW_STRONG_EFFORT` (the models behind
the skill tiers), and `WORKFLOW_CATALOG_PATH` (the catalog JSON; a synthetic one by default). Runs with no progress
for `RUN_STALE_AFTER_SECONDS` are failed as stalled. A `for_each` may run at most 100 items (the engine's default
`Caps.max_items`; this repository doesn't change it). `ASSISTANT_MAX_MESSAGES_PER_DAY` (default 60, 0 turns the assistant off) caps assistant messages, each a worker run.
`WORKFLOW_TRIGGERED_RUNS_MAX_PER_DAY` (default 10 per workflow, 0 turns triggers off) caps runs that triggers queue,
and `WORKFLOWS_DIR` is where `cli export-workflows` writes.
Migrations: 0011, 0012, 0013, 0015, 0016, 0017 and 0025.

### Running workflows

Runs take minutes and cannot execute inside a web request. The engine provides one function that claims and runs the
next queued run. Something must call it in a loop:

- A background thread started by the API process is enough to begin with. A restart interrupts the run in progress;
  it is failed by the next runner (at once with a liveness check, otherwise after `RUN_STALE_AFTER_SECONDS`) and can
  be re-run: `POST /api/workflow-runs/{id}/rerun` reuses the steps that succeeded and executes the rest.
- A separate worker process is the durable choice. More than one is safe: two runners never claim the same run.

### Rules for the port

- Workflows read and propose. Do not register a tool that approves, deploys or pushes.
- Article text, catalog content and tool results are untrusted input to the model. Keep the engine's prompt framing.
- Keep the platform maximums for token budget and agent turns set in settings.
- This repository contains synthetic data only. Do not copy enterprise data back into it.

### Facts to establish first

Listed under "Open facts to settle in the enterprise" in the plan: the data layer, the catalog's real field names, how
the assistant registers tools, where drafts go, how the user is identified, where the runner is hosted, and whether the
frontend can take the graph library.
