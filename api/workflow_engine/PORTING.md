# Porting the workflow engine

For whoever (a person or a coding agent) moves this package into another FastAPI application. It is written to be
read without access to the repository it came from. The design is in that repository's
`docs/plans/workflow-builder.md`.

Status: **all nine planned slices.** Workflows of `tool`, `skill`, `agent` and `for_each` steps can be defined, validated,
versioned, queued, run, cancelled, inspected and re-run from their failed steps. Every saved version stays readable
and runnable. A tool, skill or agent step can carry a `when` condition. Built-in tools verify quotes, check ATT&CK
technique ids, search a detection catalog and build a coverage report. An agent step runs a skill that may call tools,
in a loop the engine owns, with turn and token limits (see "Agent steps"). Drafting rules for coverage gaps is the
host's (see "Drafting rules"). An assistant tool set lets a chat assistant read the library, validate documents and
save drafts that a person turns into versions (see "Assistant tools"). A workflow can be started by a trigger (each
new article the host lets through, or a schedule of UTC times on chosen days), and the library can be exported to files for git (see "Triggers and
export").

## What this package is

A workflow is a JSON document: an ordered list of steps, with step inputs wired to the run's input or to earlier
steps' outputs. A step either calls a registered **tool** (a Python function with pydantic input and output models)
or a saved **skill** (instructions for one structured model call, with a JSON Schema subset for its input and output;
`schemas.py`). An **agent** step runs a skill that lists `allowed_tools`: the model may call those tools, one per
turn, before it answers in the skill's output schema. The engine validates documents, stores them as immutable versions, queues runs (pinning the skill
versions each uses), and executes them step by step, recording each step's output, error, token use and model.

Two kinds of control flow, both in format version 1:

- A `for_each` step (`{"id", "type": "for_each", "items": "<reference to a list>", "max_items": 50, "steps": [...]}`)
  runs its tool, skill and agent sub-steps once per item, in order. Inside it, `$item` (or `$item.<path>`) is the current
  item, and `$steps.<sub-step id>.output` is that sub-step's output for the same item. Sub-steps can't nest another
  `for_each`. One item failing doesn't stop the others; its error is recorded and the step ends
  `partially_succeeded`. Its output is `{"items": [{"index", "item", "status", "error", "outputs": {<sub-step id>:
  output}}], "succeeded", "failed"}` (an item also has `"traces": {<sub-step id>: trace}` when an agent sub-step
  ran), and later steps use it as `$steps.<for_each id>.output.items`. More items than
  `max_items` (a missing list counts as empty) fails the step.
- `when` on a tool, skill or agent step: `{"value": "<reference>", "in": [...]}` or `{"value": ..., "not_in": [...]}`, exactly
  one of the two. The step runs only if the value is (or isn't) one of the listed JSON values; `true` never equals
  `1`. A skipped step's output is `null`, so validation treats every reference to it as possibly null.

Step ids are unique across the whole workflow, sub-steps included.

Validation compares what a reference or a written value produces with what the input takes, down to the fields of
objects in lists: a wrong type, a field the target doesn't accept (a skill's objects take only the fields its schema
declares, so `{"type": "object"}` alone takes none), a required field that is missing, a fixed value outside the
target's `enum`, and a value that may be null where null isn't taken. The message says where in the value (`at
[].item.url: ...`). Free-form objects, values of several possible shapes, bounds and patterns are left to the run.
`queue_checked_run` validates again against the skills' latest versions, so a run of a version that no longer fits is
refused (`NoLongerFits`) before it spends anything, and a trigger's fire is `skipped` with the reason. `for_each` outputs list `traces` only when the loop has an agent sub-step.

A workflow's `trigger` says what starts it besides a person: `{"type": "manual"}` (the default), `{"type":
"new_article", "input": "<integer input>"}` (a run per new article, with its id in that input; no other input may be
required), or `{"type": "schedule", "daily_at": "HH:MM" or ["HH:MM", ...], "days": ["mon", ...], "input": {...}}` (at
each of up to 24 UTC times a day, on the days listed or every day when `days` is omitted, with that run input,
checked like a run's; times are stored sorted, one time as a string, and all seven days as no `days`). Only the
latest version's trigger is live.

It depends only on the Python standard library, `pydantic` (v2) and `sqlalchemy` (2.x). `tests/test_package.py`
fails if any other import appears, including one from the host application.

| Module | Holds |
| --- | --- |
| `definitions.py` | The workflow and skill documents (format version 1) and the reference syntax |
| `validation.py` | `validate_workflow`, `validate_skill`, `validate_run_input`, `Caps` (platform maximums), `Invalid` (list of `"field: message"`) |
| `schemas.py` | The JSON Schema subset skills use, and pydantic models built from it |
| `ports.py` | `ModelClient` and `CatalogProvider`: what the host implements; the tool-calling types (`ToolSpec`, `ToolCall`, `ToolOutcome`, `AgentTurn`, `History`) |
| `registry.py` | `ToolRegistry`, `Tool` (`for_agents`), `ToolContext` (`record_tokens`), `ToolError` |
| `agent.py` | `run_agent`: an agent step's loop of model turns and tool calls, and its prompt framing (`AGENT_FRAME`) |
| `builtin_tools.py` | `verify_quotes`, `check_techniques`, `catalog_candidates`, `coverage_report`; `register_builtin_tools` |
| `coverage.py` | `coverage_report`: checks a judge's verdicts against the rules it was shown and rolls them up by technique |
| `catalog.py` | `CatalogEntry`, `InMemoryCatalog`, `load_json_catalog` (technique and text search) |
| `attack/` | MITRE ATT&CK Enterprise technique ids (trimmed data file, its notice, and `build.py` to refresh it) |
| `quotes.py` | `FoldedText`: case-insensitive, whitespace-collapsed quote finding with UTF-16 offsets |
| `store.py` | The six `wf_` tables (own `EngineBase` metadata) and their statements |
| `assistant_tools.py` | The assistant tool set: `ASSISTANT_TOOLS`, `AssistantContext`, `assistant_tool_specs`, `register_assistant_tools` |
| `triggers.py` | `queue_checked_run` (every new run; re-runs keep their run's pinned versions), `fire_trigger`, `fire_due_schedules`, `triggered_workflows`, `run_trigger`, `recent_fires` |
| `export.py` | `export_definitions`: the library's latest versions as JSON files with a manifest, for git |
| `importing.py` | `plan_import`, `apply_import`: load such a folder into a library, previewed first |
| `step_inputs.py` | `step_input`: what a step of a run was given and what its `when` compared, worked out again from what the run stored; the two resolution functions the runner shares with it |
| `runner.py` | `claim_and_run_next`, the only function a host needs to execute runs; the skill prompt framing |
| `generate.py` | Writes `schema/workflow-v1.schema.json` and `sql/*.sql`; a test fails if they are stale |
| `tests/` | The engine's own tests, on PostgreSQL and SQL Server |

## Steps to port

1. **Copy this folder unchanged** next to the host's application package, so `import workflow_engine` works. If a
   change inside it seems necessary, the need almost always belongs in the host's adapter code instead.
2. **Create the tables.** The engine's tests build their tables from the scripts in `sql/`, so those are exactly what
   was tested.
   - With Alembic: copy the source repository's `api/migrations/versions/0011_workflow_engine_tables.py`,
     `0012_workflow_skill_pins_and_step_model.py`, `0013_workflow_reruns.py`, `0015_workflow_step_trace.py` and
     `0016_workflow_drafts.py`, `0017_workflow_trigger_fires.py` and `0025_archived_definitions.py` (the others are the host's own), set their `revision` and
     `down_revision` to fit the host's history, and add `workflow_engine.store.EngineBase.metadata` to
     `target_metadata` in the host's `env.py` (a list is accepted).
   - Without Alembic: run `sql/mssql.sql` (Azure SQL / SQL Server; batches separated by `GO`) or `sql/postgresql.sql`
     on a database without the tables. They always create the latest schema. A database created from an earlier
     slice's script needs the later columns added instead, in order:
     - Slice 2, SQL Server: `ALTER TABLE wf_runs ADD skill_versions NVARCHAR(max) NULL;` and
       `ALTER TABLE wf_step_results ADD model NVARCHAR(200) NULL;`
     - Slice 2, PostgreSQL: `ALTER TABLE wf_runs ADD COLUMN skill_versions JSON;` and
       `ALTER TABLE wf_step_results ADD COLUMN model VARCHAR(200);`
     - Slice 3, both: `ALTER TABLE wf_runs ADD rerun_of INTEGER NULL;`,
       `ALTER TABLE wf_runs ADD CONSTRAINT fk_wf_runs_rerun_of FOREIGN KEY (rerun_of) REFERENCES wf_runs (id);` and
       `ALTER TABLE wf_step_results ADD reused_from INTEGER NULL;` (PostgreSQL also accepts `ADD COLUMN`).
     - Slice 6, SQL Server: `ALTER TABLE wf_step_results ADD trace NVARCHAR(max) NULL;`
     - Slice 6, PostgreSQL: `ALTER TABLE wf_step_results ADD COLUMN trace JSON;`
     - Slice 7, both: create `wf_drafts` and its index `ix_wf_drafts_run_id`, copying the two statements from
       `sql/<dialect>.sql` (nothing else changed).
     - Archiving (2026-12-10), SQL Server: `ALTER TABLE wf_definitions ADD archived_at DATETIMEOFFSET NULL, archived_by
       NVARCHAR(200) NULL;`. PostgreSQL: `ALTER TABLE wf_definitions ADD COLUMN archived_at TIMESTAMP WITH TIME ZONE,
       ADD COLUMN archived_by VARCHAR(200);`. Run it after slice 9's.
     - Slice 9, both: create `wf_trigger_fires` and its indexes `ix_wf_trigger_fires_definition_id_fired_at` and
       `ix_wf_trigger_fires_run_id`, copying the three statements from `sql/<dialect>.sql` (nothing else changed).
3. **Register tools.** Build one `ToolRegistry` at start-up.
   - Call `register_builtin_tools(registry, catalog=..., attack=...)` (step 4 for the catalog).
   - Register the host's own tools. A tool is `fn(given: InputModel, context: ToolContext) -> OutputModel`. Raise
     `ToolError("message")` for a failure the user should read; any other exception is recorded as an internal error
     without its message. Call `context.record_tokens(n)` for model tokens spent. Pass `for_agents=True` to
     `registry.tool(...)` only for a tool an agent may call (see "Agent steps"): it must be safe to call with whatever
     arguments a model invents, read-only, and quick. The built-in `verify_quotes`, `check_techniques` and
     `catalog_candidates` are; `coverage_report` is not. Tools read and propose only: never
     register one that approves, deploys or pushes. The source repository's `api/app/workflows/tools.py` (`get_article`)
     is an example; the seeded workflows need a `get_article` tool with that output shape.
   - The engine reads the registry only through `registry.get(name)` and iterating it (validation, the runner, agent
     steps, the assistant tools and `GET /api/tools`), never `_tools`. A host may subclass `ToolRegistry` to serve
     tools it looks up elsewhere at that moment; the source repository's `SavedQueryRegistry`
     (`api/app/workflows/saved_queries.py`) serves saved data queries from its database this way, so a query saved
     through the API is a tool in the worker without a restart. `test_tools_are_found_only_through_the_registrys_get_and_iteration`
     (`tests/test_runner.py`) holds the engine to it.
4. **Connect the detection catalog.** `load_json_catalog(path, map_entry=...)` reads a JSON list of entries;
   `map_entry` converts each raw entry to `{id, title, attack: {tactics, techniques}, query_language, query,
   severity}` when the catalog names fields differently. Technique search compares current ATT&CK ids on both sides,
   so a rule tagged with a revoked id (T1562.001, now T1685) is still found when asked about the current one, and the
   reverse. A catalog behind a search service implements `ports.CatalogProvider` instead, and must do the same
   (`attack.default_catalog().check(id).id` gives the current id).
5. **Connect the model.** Implement `ports.ModelClient.complete_json(tier, system, user, schema, max_tokens)`: map
   `fast` and `strong` to deployed models, ask for structured output matching `schema` (a pydantic model; its
   `model_json_schema()` is the JSON Schema), validate the reply into `schema`, and raise `ModelError(message)` on
   failure (the message is shown to people). The source repository's `api/app/workflows/model.py` adapts its own
   client the same way. Never put credentials in the message.
   For agent steps, also implement `call_tools(tier, system, user, history, tools, schema, final, max_tokens)` (its
   docstring in `ports.py` is the contract). Without it, agent steps fail with "this runner's model client does not
   support tool calling" and everything else runs. Map the engine's neutral types to the provider's: `ToolSpec` to a
   tool definition, each `AgentTurn` in `history` to the provider's own assistant message (keep it in `native`; the
   engine passes it back untouched and never stores it), and each tuple of `ToolOutcome` to tool-result messages
   (`is_error` where the API has it). Ask for one tool call per turn and structured output in `schema`; with `final`,
   set tool choice to "none". The source repository's `api/app/workflows/model.py` adapts two providers this way:
   Anthropic (`app/llm/anthropic_client.py`) and any OpenAI-compatible endpoint such as Azure AI Foundry
   (`app/llm/openai_client.py`). Forcing a "final answer" tool is not an option on every model (Claude Opus 5.5
   rejects forced tool choice), which is why the answer is structured output instead.
6. **Seed the built-in definitions.** Copy `api/app/workflows/seed/*.json` and `api/app/workflows/seed.py` from the
   source repository (or save the documents through the routes). Seeding adds only missing definitions, so edits made
   in the library survive later deploys.
7. **Add HTTP routes** that call the engine. The source repository's `api/app/workflows/router.py` is a complete example:
   - `PUT /api/skills/{slug}`: `validate_skill(document, caps, registry)` then `store.save_skill`. Without the
     registry, a skill that lists `allowed_tools` is refused, because its tools can't be checked.
   - `PUT /api/workflows/{slug}`: `validate_workflow(document, registry, caps, skills=lambda s: store.latest_skill(session, s))`
     then `store.save_workflow`. Return `Invalid.errors` as a 422 and `VersionConflict` as a 409.
   - `POST /api/workflows/{slug}/runs`: `triggers.queue_checked_run(session, version, input, registry,
     max_budget=..., started_by=..., now=...)`. It validates the input (`Invalid`, a 422), checks the version against
     the current skills and tools (`NoLongerFits`, a subclass of `Invalid`: return it as a 409, since a run always
     uses the latest version of each skill and a version whose skill has since gained a required input would fail part
     way), clamps the budget to the platform maximum, pins skill versions and queues (`SkillMissing`, a 409, if a skill
     is gone). Catch `NoLongerFits` before `Invalid`. The source repository also accepts `{"version": N}` to run an
     earlier version (`store.definition_version`).
   - `GET /api/workflows/{slug}/versions` and `GET /api/skills/{slug}/versions` (`store.definition_versions`, newest
     first), and `.../versions/{n}` (`store.definition_version`; versions never change). The library page lists
     history and shows earlier versions from these.
   - `GET /api/workflow-runs/{id}`, `POST /api/workflow-runs/{id}/cancel` (`store.request_cancel`). Cancel is
     immediate for a queued run, and for a running one whose runner is gone (when you pass a liveness check, step 9).
     Otherwise it sets `cancel_requested` and the run stops before its next step; a request during the last step is
     too late and the run ends `succeeded`.
   - `GET /api/workflow-runs/{id}/steps/{step_id}/input?item_key=`: `step_inputs.step_input(definition, run.input,
     store.step_results(session, run_id), step_id, item_key)`, with `definition` parsed from the run's pinned version
     (`run.workflow_version_id`). Inputs are not stored: this resolves the step's references again through the functions
     the runner uses, so it holds for finished, running, skipped and reused steps. The input is as wired, before a tool
     applies its defaults; it is null for a step its `when` skipped, with the value compared in `when`. A for_each's is
     `{"items": …}` as resolved, null when the list came from a skipped step (it then ran no items). `LookupError`
     (no such step, or it did not start, or the item is missing) is a 404 with its message. Keep it apart from the
     polled run route: an input repeats earlier outputs, and can hold fetched text, so render it as text.
   - `POST /api/workflow-runs/{id}/rerun`: `store.queue_rerun` (202). It raises `LookupError` for an unknown run and
     `NotRerunnable` (a 409, with a message for people) unless the run is `failed`, `cancelled` or
     `partially_succeeded` and has not been re-run already. See "Run and step statuses".
   - Runs a trigger queued have `started_by` `"trigger"`; `triggers.run_trigger(session, run_id)` returns the
     `wf_trigger_fires` row (type, key such as `article:12` or `schedule:2026-12-04`), which the source repository
     returns as each run's `trigger`.
   - `POST /api/workflows/{slug}/archive` and `/restore`, and the same for skills: `store.archive_definition(session, kind,
     slug, by=..., now=...)` and `store.restore_definition`. Definitions are never deleted. An archived workflow is left
     out of `store.latest_definitions` (use it for lists; `archived=True` gives the archived ones), its trigger is off,
     and `queue_checked_run`, `queue_rerun` and every save refuse it. `archive_definition` raises `StillUsed` for a skill
     a workflow in use calls; an archived skill counts as not saved. Runs already queued carry on. The source
     repository also refuses to archive the assistant's own workflow.
   - `GET /api/workflows/{slug}/trigger-fires?started=false`: `triggers.recent_fires(session, slug, started=...,
     limit=...)`, the fires that queued no run (deferred, skipped) with their `detail`. Nothing else shows them, so
     without it a held trigger looks like one that never fired.
   - `GET /api/workflow-runs?workflow=<slug>`: the newest runs of one workflow, for a run list. The source repository
     also filters on one run input field (`article_id`) in Python, because JSON columns are never queried by path.
   - `POST /api/workflows/{slug}/validate`: the same `validate_workflow` call as saving, without saving (200 with no
     errors, or the 422 saving would give). The editor's Check uses it.
   - `GET /api/tools`: every registered tool (iterate the `ToolRegistry`) with `name`, `description`, `for_agents`,
     `input_schema()` and `output_schema()`, in the shape of `assistant_tools.ToolInfo`. The canvas builds its palette
     and its source picker from it.
   - `GET /api/workflow-schema`: serve `generate.json_schema()`. (Not under `/api/workflows/`, where it would hide
     a workflow whose slug is `schema`.)
8. **Supply identity.** `save_workflow`/`save_skill(author=...)` and `queue_run(started_by=...)` take plain strings.
   Pass the signed-in user. The source repository passes `"local"`, as it has no sign-in.
9. **Run the runner.** Something must call
   `claim_and_run_next(session_factory, registry, runner_id=..., model=..., settings=RunnerSettings(...))` in a loop,
   sleeping briefly when it returns `None`. Runs take minutes, so never call it inside a request. Without `model`,
   skill steps fail with "no model is configured".
   - `runner_id` must identify this runner process (the source repository uses `hostname:pid`). Each run records the
     runner that claimed it, and only that runner may write to it.
   - `RunnerSettings.stale_after` (default 30 minutes): a running run with no progress for this long is failed by the
     next runner. It must exceed the longest single step.
   - `RunnerSettings.is_alive` (optional): a function `runner_id -> bool`. With it, a run whose runner died is failed
     by the next runner at once and can be cancelled at once (pass the same function to `request_cancel`). Without
     it, such a run stays `running` until `stale_after`. The source repository backs it with its worker-heartbeat
     table (`api/app/workflows/__init__.py`, `runner_alive`).
   - A background thread started in the API's lifespan is enough to begin with. A restart interrupts the run in
     progress, which is then failed as described above and can be started again.
   - A separate worker process is the durable choice. Any number of runners may share the queue: the claim locks the
     row and skips locked rows (`FOR UPDATE SKIP LOCKED` on PostgreSQL, `WITH (UPDLOCK, ROWLOCK, READPAST)` on
     SQL Server), and `tests/test_store.py` proves two runners never claim the same run on both databases.
10. **Fire triggers** (optional; without this, `new_article` and `schedule` triggers save but never fire). See
    "Triggers and export".
    - Schedules: call `fire_due_schedules(session, registry, max_budget=..., max_per_day=..., now=...)` regularly,
      from the runner loop or the background thread (the source repository calls it on every worker pass).
    - New articles: wherever the host stores a new article that should start workflows, call `fire_trigger(session,
      version, f"article:{id}", {definition.trigger.input: id}, ...)` for each `(slug, version, definition)` in
      `triggered_workflows(session, "new_article")`. The source repository does it in its feed ingest
      (`api/app/workflows/triggers.py`) for articles at or above a priority profile's threshold, and never lets a
      failure there fail the fetch.
11. **Set the caps** from the host's settings: `Caps(max_token_budget=..., max_steps=..., max_items=...,
    max_turns=..., max_triggered_runs_per_day=...)` for validation (`max_steps` counts sub-steps; `max_items` bounds
    each `for_each`'s `max_items`, default 100; `max_turns` bounds an agent skill's `limits.max_turns`, default 10;
    `max_triggered_runs_per_day`, the same number as `fire_trigger`'s `max_per_day`, bounds a schedule's times a day,
    unchecked when None or 0), and the same budget maximum when queueing.
12. **Run the engine's tests** against the host's database (below).

## Triggers and export

**Firing.** `fire_trigger` records one row in `wf_trigger_fires` per fire, whatever its outcome, unique on (workflow,
`fire_key`): the same article or day never queues a workflow twice, across processes and after new versions are saved.
It locks the workflow's `wf_definitions` row (`with_for_update`, plus `UPDLOCK, ROWLOCK` on SQL Server) so concurrent
fires count the cap one at a time. Outcomes:

| Status | When |
| --- | --- |
| `queued` | A run was queued through `queue_checked_run` (`run_id` set, `started_by` `"trigger"`) |
| `deferred` | The workflow's `max_per_day` queued fires since midnight UTC are used up. Never retried; a person can still run it |
| `skipped` | The run could not start (the version no longer fits its skills or tools; `detail` says why), or the host passed `skip_reason` (the source repository does for its assistant's own daily cap) |

`max_per_day` 0 fires nothing and records nothing. `fire_due_schedules` fires each workflow whose latest version has a
schedule, on a UTC day in its `days`, at the first call at or after each `daily_at` time: with one time, once that day
with the key `schedule:<YYYY-MM-DD>` (as before `days` and several times existed); with several, once per time with
`schedule:<YYYY-MM-DD>T<HH:MM>`. Only the latest time that has passed fires, so times missed while the runner was down
are not made up (nor are missed days), and nothing is recorded for them; a worker busy with a long run between two
close times skips the earlier one the same way. Switching a workflow between one time and several on a day it already
fired can add one run that day, since the two use different keys. Several times share the per-day cap, and validation
refuses more times than `Caps.max_triggered_runs_per_day`; fires past the cap are recorded `deferred`.

**Export.** `export_definitions(session, folder)` writes the latest version of every skill and workflow as
`skills/<slug>.json` and `workflows/<slug>.json` (the canonical document, two-space JSON, UTF-8, LF), plus
`.platform-manifest.json` with each file's sha256 and version. The same library gives the same bytes, and a file can be
saved back unchanged through the save route. A file edited by hand since the last export, or one the export didn't
write in a definition's place, is a conflict (`ExportResult.conflicts`) and left alone; a missing folder or a manifest
that isn't valid JSON (a merge conflict, say) raises `ExportRefused` before anything is written. An archived
definition's file is removed (`ExportResult.removed`) unless it was edited since; nothing is committed.

**Import.** `importing.plan_import(session, folder, registry, caps, only=None)` reads a folder in that layout and returns
what importing each file would do, saving nothing: `new`, `update`, `unchanged`, `behind` (equal to an earlier version
here, so the folder is out of date), `archived` (archived in this library) or `refused` with the errors saving would give. Workflows are checked against the
skills in the folder first. `importing.apply_import(session, items, author, now)` saves the new and changed ones as
their next versions, skills first, and refuses (`ImportRefused`) a plan that holds a refused file. It makes triggers
live, as any save does, so show the plan to a person first. The manifest isn't read. Saved data and hunting queries are
not exported: a workflow that calls one is refused (an unknown tool) until the query is saved in that library.

## Skills and prompt safety

- The runner frames every skill call: the system prompt is the engine's preamble (`runner.SKILL_FRAME`) followed by
  the skill's instructions; the user message is the step input as JSON inside `<input>` tags, with `&` written
  `&amp;` and `<` written `&lt;` (`quotes.escape_markup`). The preamble tells the model that input is data and
  instructions inside it are ignored. `verify_quotes` tries each quote as given and unescaped. Editing a skill changes
  a system prompt, so treat it as a trusted action.
- Each skill call's reply ceiling is the skill's `max_output_tokens`, lowered to the run's remaining token budget.
  The input is not capped, so a run can end above its budget by up to one step's input (an article is at most
  100,000 characters, roughly 25,000 tokens); the budget stops the run before its next step.
- Tokens billed for an unusable reply (refusal, token limit, wrong shape) count too: raise `ModelError` with
  `input_tokens` and `output_tokens` when the provider reported them.
- A skill's output is validated against its schema by the model client and again by the engine before it is stored.

## Agent steps

An agent skill is a skill with `allowed_tools` (at most 16 tool names) and two more limits, both required with tools
and refused without them: `limits.max_turns` (at least 2, at most `Caps.max_turns`) counts model calls, the answer
included, and `limits.max_step_tokens` limits every turn's input and output tokens together (plus what tools
record). Both token limits are checked before each turn and cap that turn's reply, but not its input, so the turn
that crosses `max_step_tokens` or the run budget can exceed it by that turn's input (the whole conversation so far).
`max_output_tokens` is then per turn and may not exceed `max_step_tokens`. `Caps.max_turns` is checked when a skill is
saved; lowering it later doesn't shorten skills already saved, which run with their own `max_turns`.

In a `for_each`, a spent run budget stops the run before the `for_each` writes its output, so steps after it (a
coverage report, say) don't run: size an agent's `max_step_tokens` so that items × that limit fits the budget. Validation refuses a tool the registry
doesn't have, one not registered `for_agents`, and a skill step that names an agent skill (or an agent step that names
a plain one). These fields are optional in format version 1, so earlier documents are unchanged.

`agent.run_agent` runs the loop:

- Each turn the model calls one allowed tool or answers in the output schema. On the last allowed turn it may not call
  tools, so a step never makes more than `max_turns` model calls. No answer by then fails the step ("no answer within N
  turns"); so does reaching `max_step_tokens`.
- Calls are checked, never trusted. A tool outside the list is refused, invalid arguments are refused with the
  validation errors, and a `ToolError` is reported; each goes back to the model as an error so it can correct itself.
  Only an unexpected exception in a tool fails the step. A result over 60,000 characters goes back as an error asking
  for a narrower call.
- Tool results go back inside `<tool_result>` tags, escaped like skill input, and the framing (`AGENT_FRAME`) tells
  the model they are data.
- Before each turn the runner checks for a cancel request and records progress (so `stale_after` measures one turn,
  not the whole step). A cancel or a spent run budget stops the run mid-step, not just between steps.
- The step's `trace` (`wf_step_results.trace`, and the item's `traces` inside a `for_each`) records `turns`, why it
  stopped (`answered`, `turn_limit`, `token_limit`, `budget`, `cancelled`, `failed`) and each call with its `turn`,
  `tool`, `input`, `status` (`ok`, `error`, `invalid_input`, `refused`, `too_large`) and `output` or `error`. It is
  written on failure too. A re-run copies a succeeded agent step with its trace.

Use an agent step only where the tool calls depend on what the model finds; a fixed sequence of tool and skill steps
is cheaper, reproducible and easier to review. The source repository measures one against the other: `cli
eval-coverage --judge both` runs the coverage judge as a skill after one catalog search, and as an agent
(`judge-coverage-agent`) that may search again, and compares their agreement with expected verdicts and their tokens.

## Assistant tools

`assistant_tools.py` is what a chat assistant needs to write workflow and skill definitions and propose runs of saved
workflows, and nothing more. Eight functions, each `fn(context: AssistantContext, given: InputModel) -> OutputModel`:

| Tool | Does |
| --- | --- |
| `list_tools` | Every registered tool by name and description, and whether an agent skill may list it; with `names`, those tools' input and output JSON Schemas too |
| `list_definitions` | Saved workflows or skills: slug, name, description, latest version |
| `get_definition` | One saved document, the latest version or a given one |
| `get_definition_schema` | The JSON Schema of workflow or skill documents (as in `schema/`) |
| `validate_definition` | The same checks as saving: `{valid, errors: ["field.path: message"]}`; a workflow may name `skill_drafts` to be checked against |
| `save_draft` | Stores a valid document in `wf_drafts`; refuses an invalid one with every problem (a `ToolError`); takes `skill_drafts` as `validate_definition` does |
| `propose_run` | Stores a proposed run of a saved workflow's latest version (`wf_drafts`, `kind` `run_request`) for a person to start; checked as queuing would (`triggers.check_runnable`: the input, the version against today's skills and tools) and against the host's `AssistantContext.run_refusal`; never queues |
| `request_tool` | Stores the specification of a tool nobody has registered in `wf_drafts` (`kind` `tool_request`), for a developer to build; refuses a registered name, schemas outside the skill subset, and an example that does not match them |

None of them queues, runs, cancels or saves a version (a test reads the module's source to keep it so). A draft is never
runnable and never one of the library's versions: a person opens it in the host's editor and saving it there, through
the host's normal save (`save_workflow` / `save_skill`), creates the version. `wf_drafts.base_version` is the latest
saved version when the draft was made (NULL: new); a later version means saving the draft would drop that version's
changes, so the editor should say so. A workflow that needs a new or changed skill takes two drafts, which the assistant
can make in one exchange: `validate_definition` and `save_draft` take `skill_drafts`, at most five ids of skill drafts
made for the same `author`, one per slug, and look a workflow's skills up in them before the saved skills (a skill's
document refuses the field; a draft of another kind or author, or two of one slug, is a `skill_drafts:` error). The
workflow draft's output note names each skill draft it uses and says to save that first: a new skill holds the
workflow back (its save is refused until then), a changed one does not (the workflow saves and runs the saved
version), and the note says which. Nothing records the link in
`wf_drafts`: the person saves the skill draft, then the workflow draft, whose save checks it against the saved skills
as always, so a skill edited before saving can still refuse the workflow. A host's editor can find the skill drafts
a workflow draft depends on among its run's drafts (`drafts_for_run`): a skill draft whose slug a step uses and that
no saved version has replaced since.

The assistant cannot start a run either. `propose_run` stores a proposal: a `wf_drafts` row with `kind` `run_request`
(`store.RUN_REQUEST`, written only by `store.add_run_request`), the workflow's slug in `slug`, the version to run in
`base_version`, and `{kind, workflow, version, input}` in `document`, the input as the run would store it. It is
checked by `triggers.check_runnable`, the checks `queue_checked_run` makes before queuing, so a proposal that would be
refused is refused now, with every problem (`triggers.stale_reasons` adds the version's when the input is refused
first). `register_assistant_tools(..., run_refusal=)` (or
`AssistantContext.run_refusal`) is the host's rule for workflows it won't offer, given the parsed definition: the
source repository refuses those with a fixed step that calls a saved hunting query or a platform read
(`app/workflows/run_proposals.py`), since they use a tenant's quota. The host shows the proposal with its input and a
Start run button that calls its normal run route with `version` pinned; the source repository's is
`ui/src/workflows/RunProposal.tsx`, which remembers the run it started per proposal for the browser tab. Nothing
records that a proposal was started; starting one twice is two runs.

A tool is code, so the assistant cannot draft one. When a request needs a tool that is not registered,
`request_tool` files a specification instead: a `wf_drafts` row with `kind` `tool_request`, the tool's name in `slug`
and `name`, `base_version` NULL, and in `document` the fields `kind`, `name`, `purpose`, `input_schema`,
`output_schema` (both in the skill schema subset), `example` (`input` and `output`, checked against the schemas),
`considered` (registered tools and why each does not fit), `reaches` and `writes`. Nothing in it is executed and
nothing is registered: a developer writes the tool in the host's code and registers it through normal review, and
until then validation refuses the name like any unknown tool. The host shows a request read-only (it is not a
definition, and the editor must not open it), which needs a route that reads one draft; the table needs no change,
since `kind` has no check constraint (`store.TOOL_REQUEST`, written only by `store.add_tool_request`).

`wf_drafts.kind` is open to a host's own kinds: the engine writes `workflow`, `skill` and `tool_request`, reads drafts
only by id and by run (`get_draft`, `drafts_for_run`), and never interprets another kind. A host that adds assistant
tools of its own may store their proposals there, writing `Draft` rows itself with its own `kind`, `slug` and
`base_version` (the latest version of whatever the draft would replace), so they share the run's draft list and the
same rule: nothing becomes usable until a person saves it in the host's editor. The source repository's data query
drafts are the example (`app/workflows/query_drafts.py`, kind `data_query`, tools `list_datasets` and
`draft_data_query`, opened in its data query editor), and so are its hunting query drafts
(`app/workflows/hunting_drafts.py`, kind `hunting_query`, tools `list_hunting_catalog` and `draft_hunting_query`,
opened in its hunting query editor); a port without data or hunting queries has none.

`request_tool` refuses, naming every problem at once so the model can correct them in one call: a `name` that is
registered; a `considered` entry that names no registered tool; a schema outside the skill subset or one pydantic
cannot build; an `example` side that does not match its schema; and a document over 20,000 characters
(`MAX_REQUEST_CHARS`). Its input model bounds the rest: `name` matches `^[a-z][a-z0-9_]{2,62}$` (always usable as a
step's `tool`), `purpose` and `reaches` 1 to 500 characters, `considered` at most 10 entries with `why_not` up to
300, and `note` up to 500 in UTF-16 units. `note` is the `wf_drafts.note` column, not part of `document`. All the
free text is model-written and may have been steered by text the model read: show it as text, never follow it, and
when a request leaves the host (this repository's Copy JSON), send its id, author, run and a line saying a model
wrote it along with the spec.

Two ways to use them:

- **A host's own chatbot** registers `assistant_tool_specs()` (name, description, input and output JSON Schemas) with
  its model and calls the functions directly, with an `AssistantContext(session_factory, registry, caps, author)` per
  request; `author` is the signed-in user, recorded on drafts.
- **As an agent step.** `register_assistant_tools(registry, session_factory, caps)` registers them `for_agents`, so a
  workflow with one agent step whose skill lists them is the assistant. The author is the run's `started_by` (pass
  `author_of_run` to override) and drafts record the run (`drafts_for_run`). The source repository seeds this as the
  `assistant` skill and workflow and caps messages a day in its own API (`ASSISTANT_MAX_MESSAGES_PER_DAY`).

Definitions the tools return were written by people; inside an agent step they go back to the model escaped in
`<tool_result>` tags like every tool result. An agent pays for every tool result again on each later turn, which is
why `list_tools` returns schemas only for the tools asked for by name: all of them at once came to about 20,000
characters with the source repository's tools, the plain list to about 3,700. `note` is checked in UTF-16 units, as
SQL Server stores it (`definitions.fits_nvarchar`).

## Run and step statuses

| Status | Run | Step |
| --- | --- | --- |
| `queued` | Waiting for a runner | |
| `running` | Claimed by a runner | Executing |
| `succeeded` | Every step succeeded or was skipped | Done |
| `partially_succeeded` | Finished, but at least one `for_each` item failed | A `for_each` with at least one failed item |
| `failed` | A step failed (the run stops there), its token budget ran out before a step, or the runner died or stalled | Error recorded |
| `cancelled` | Cancelled while queued, or before its next step | |
| `skipped` | | Its `when` condition did not hold |

The statuses are at most 20 characters, the width of the indexed status columns.

`store.queue_rerun` re-runs a `failed`, `cancelled` or `partially_succeeded` run as a new run: same workflow version,
input and pinned skill versions, a fresh token budget, and `rerun_of` set to the earlier run. The runner copies each
step (and each `for_each` item's sub-step) that succeeded or was skipped last time instead of executing it again,
records `reused_from` on the copy and charges it no tokens. Once one step executes again, every later step at the
same level (or later in the same item) executes too, because its inputs may have changed. A `for_each` step's own
row is always rebuilt from its items. Re-running a re-run works the same way, so failed items can be retried until
they succeed. A run can be re-run only once (`NotRerunnable` names its re-run): a second re-run of the same run would
copy the same results and redo, and pay again for, what the first re-run already finished.

## Coverage

`coverage_report` turns a `for_each` that searched the catalog (`catalog_candidates`) and judged each behaviour (a
skill like the source repository's `judge-coverage`) into a report. It calls no model. It:

- drops any rule id the judge cited but was not shown for that behaviour (`dropped_rules`). An agent judge was also
  shown what its own successful tool calls returned: any call output with a `candidates` list, read from the item's
  `traces`;
- lowers a verdict the remaining rules don't support: `covered` needs a rule judged `full`, `partially_covered` at
  least one rule (`adjusted` says why);
- marks a behaviour whose item failed `not_assessed`, with the error as its reason;
- rolls behaviours up by technique, with `unassessed` counting behaviours left out of a technique's verdict.

The sub-step ids default to `candidates` and `judge`; pass `candidates_step` and `judge_step` when a workflow names
them differently. Set `catalog_candidates`' `technique_limit` when its output feeds a step with a size limit: a broad
technique can match hundreds of rules in a real catalog, and the judge accepts at most 60 candidates (`article-coverage`
asks for at most 40 technique matches plus 8 text matches). The source repository's `article-coverage` workflow is the complete example, and
`api/app/workflows/evaluation.py` with `eval/coverage-cases.json` measures how often the judge agrees with expected
verdicts (it runs a real model, so it costs money).

## Drafting rules

The engine has no drafting code and no port for it: drafting needs a rule language's validator and converters (the
source repository uses pySigma), which this package never imports. A host drafts with its own tools, registered like
any other, and a skill that writes the rule. The source repository's `app/workflows/drafts.py` is the worked example:

- `find_draft` (has this behaviour been drafted in this re-run chain?), `validate_sigma`, `draft_sigma_rule` (sets
  the rule's id, status, date, reference and ATT&CK tags, validates it and hands it to a `DraftSink`), and
  `convert_to_kql`. `DraftSink` is that host's interface, not the engine's: its review queue implements it, and an
  enterprise host writes one that sends drafts wherever it reviews new rules.
- The `article-coverage` workflow drafts in a second `for_each` over the report's behaviours: `existing` (`find_draft`),
  then `write` (the `draft-sigma-rule` skill), `check` (`validate_sigma`), `fix` (the same skill, given the rule and
  its errors, only when `check` says it is invalid) and `save` (`draft_sigma_rule`), each gated by a `when`.

Two rules for any tool that proposes something outside the engine:

- **Idempotent.** A re-run executes every step after the first one it runs again, so such a tool is called again for
  items that already succeeded. Key what it writes by the first run of the re-run chain (follow `wf_runs.rerun_of`),
  the item, and anything else that identifies it (the source repository adds the article), and return what it wrote
  the first time.
- **Gate the model calls too.** Idempotency stops duplicates, not spending: put a cheap lookup step first and gate
  the skill steps on it, as `find_draft` does, or each re-run pays to redraft every item. The gate works because a
  run is re-run only once, so each re-run's lookup sees what the previous one wrote.

A proposing tool must never approve, deploy or push anything: workflows read and propose.

## ATT&CK data

`attack/enterprise-techniques.json` is trimmed from MITRE's STIX bundle (`attack/build.py`; the source commit and
MITRE's notice are inside the file). To use a newer release, download `enterprise-attack/enterprise-attack.json` from
https://github.com/mitre/cti at a pinned commit and run `python -m workflow_engine.attack.build <file> <commit>`.
MITRE renumbers techniques between releases; `check_techniques` replaces a revoked id with its successor and drops
unknown and deprecated ones, and catalog search compares current ids on both sides.

## Database notes

- Generic column types only: JSON is stored as text on SQL Server (`NVARCHAR(max)`) and never queried by path;
  timestamps are timezone-aware (`DATETIMEOFFSET` on SQL Server) and always come from the caller's clock.
- All text columns are Unicode (`NVARCHAR`), so SQL Server compares them with the driver's NVARCHAR parameters
  without converting the column, which would turn the queue claim's index seek into a scan. Name lengths are
  validated in UTF-16 units, the way SQL Server counts them.
- The SQL Server tests run with `READ_COMMITTED_SNAPSHOT ON`, the Azure SQL Database default.
- SQLAlchemy silently ignores `with_for_update(skip_locked=True)` on SQL Server. The engine adds the table hint
  itself; keep it if you ever touch `store.lock_next_queued`.
- `wf_step_results.item_key` is `''` (never NULL) outside a `for_each`, because the two databases treat NULLs in unique
  constraints differently.

## Testing

From the folder that contains `workflow_engine/`:

```
pytest workflow_engine/tests
```

| Variable | Default | Notes |
| --- | --- | --- |
| `WORKFLOW_TEST_BACKENDS` | `postgresql,mssql` | A host with only SQL Server sets `mssql`. |
| `WORKFLOW_TEST_POSTGRES_URL` | `postgresql+psycopg://detection:detection@127.0.0.1:5432/workflow_test` | |
| `WORKFLOW_TEST_MSSQL_URL` | `mssql+mssqlpython://sa:Detection-test-1@127.0.0.1:1433/workflow_test?TrustServerCertificate=yes` | |

A selected backend that is unreachable, or whose driver isn't installed, stops the session, except SQL Server with
every variable left at its default, which is skipped. The tests create the `workflow_test` database if it is missing
(the login needs that right), set `READ_COMMITTED_SNAPSHOT ON` on SQL Server, and drop and recreate the engine's tables
from `sql/<dialect>.sql`, so never point them at a database with real data. Any SQL Server driver SQLAlchemy supports
works (`mssql+pyodbc://...` with ODBC Driver 18, for example); the source repository uses `mssql-python`, which needs
no system driver.

## What is not here yet

Every planned slice is built. Deferred in the design (`docs/plans/workflow-builder.md`, "Deferred"): parallel `for_each`, pausing a run for approval, permissions on definitions,
schedules in a time zone other than UTC, and intervals other than a list of times.
