# Plan: Workflow builder

Status: slices 1 (engine core), 2 (behaviours and catalog), 3 (coverage workflow and run page), 4 (gap drafts) and
5 (library and graph) done on 2026-12-02, 6 (agent step) on 2026-12-03, and 7 (assistant tool set), 8 (canvas) and
9 (triggers and export) on 2026-12-04; see their notes. Every planned slice is built. Work since is in "After the slices"
and "Building with the assistant" (increments 1 and 2 of 6 done on 2026-12-10). The remaining increments are now ordered
by [agentic-workbench.md](agentic-workbench.md), a review against the owner's workbench target with the MVP it sets
(agreed on 2026-12-11); work after that date is recorded there.

Engineers compose **workflows** from **tools** and **skills** in a workbench, run them on a trigger, and review the
result. The first workflow assesses detection coverage for a threat intelligence article and drafts rules for the gaps.

The feature is built in this repository with synthetic data, pushed, then cloned inside the enterprise and merged into
an existing platform by a coding agent. Portability is therefore a requirement of every slice, not a final step. The
porting instructions are in [enterprise-handoff.md](../enterprise-handoff.md) ("Porting the workflow engine") and must
be kept current (see "Keeping the handoff current").

## What we know about the enterprise platform

These come from the platform's owner. Nothing here can be checked from this repository.

| Area | Enterprise platform | This repository |
| --- | --- | --- |
| Stack | Python, FastAPI, React, nginx | Same |
| Database | Azure SQL (SQL Server). Data layer unknown | PostgreSQL 17, SQLAlchemy, Alembic |
| Background worker | None. Can be added | `app.worker` polling a Postgres queue |
| Model access | A Foundry endpoint, OpenAI models today, Anthropic possible later | Anthropic through `LLMClient` |
| Detection catalog | One large searchable JSON file. Queries are KQL and XQL (Cortex XSIAM). Most rules carry ATT&CK fields | Approved Sigma rules in Postgres. No ATT&CK data |
| Assistant | A working chatbot, custom-built, can register new tools | None |
| Sign-in | Unknown | None |

## Decisions

| # | Decision |
| --- | --- |
| 1 | A workflow is a one-directional graph of typed steps with declared inputs and outputs. An agent is one step type (a model with an allowed-tool list, a turn limit and a token limit), not a separate concept. |
| 2 | The engine and the coverage workflow come first. The drag-and-drop canvas comes after the definition format has been used for real. |
| 3 | The existing Filtering → Extraction → Rules pipeline is not changed. Its code is reused through tools. Re-expressing it as a workflow is a later decision. |
| 4 | Tools are Python code in the repository. Engineers author only skills and workflows in the UI. No code is written or executed from the UI. Narrowed by [assistant authoring](assistant-authoring.md) decision 9: a saved data query (a structured document, never code) is also a tool. |
| 5 | Definitions are stored in SQL as immutable versions and form a shared team library. A deterministic export to files in git came in slice 9 (`cli export-workflows`). |
| 6 | Workflows read and propose. No step can approve a rule, write to the rules folder or push anywhere. |
| 7 | Slices 1 to 8 have a manual trigger only. The trigger field exists in the format from the start. Slice 9 adds `new_article` and `schedule`. |
| 8 | The audience is detection engineers comfortable with schemas and prompts. |
| 9 | The unit of coverage is a **behaviour**: one concrete technical detail from the article, with its quote and the technique(s) it maps to. Each gets `covered`, `partially_covered`, `not_covered` or `not_assessed`, plus the catalog rules that cover it. One rule may cover several behaviours. The technique view is a roll-up. |
| 10 | The catalog is reached through a search interface (by technique id, by text). The app holds no GitHub token. |
| 11 | The judge reads KQL and XQL. Gap rules are drafted as Sigma plus Defender KQL only. XQL drafting is deferred. |
| 12 | The engine uses only structured output and standard tool calling, through `LLMClient`. Skills name a model tier (`fast`, `strong`); settings map tiers to model names. |
| 13 | Agent steps run on a tool-calling loop we own. No agent framework. An OpenAI-compatible provider is added in slice 6. |
| 14 | The v1 coverage workflow uses only `tool` and `skill` steps (fetch candidates, then one judging call per behaviour). An agent-based judge is an optional later variant, compared on the evaluation set. |
| 15 | The engine exposes one host-agnostic function that claims and runs the next queued run. Here the existing worker calls it. The enterprise may call it from a background thread at first. |
| 16 | The engine owns its tables (prefix `wf_`), uses generic column types, and runs on PostgreSQL and SQL Server. Storage tests run against both. It ships SQLAlchemy models, an Alembic migration and generated SQL scripts for both databases. |
| 17 | Control flow in v1 is `condition` (skip a branch) and `for_each` (run a sub-step per item, one at a time). No free loops, no pause for approval. |
| 18 | A failed `for_each` item does not stop the run. The run ends `partially_succeeded` (renamed from `succeeded_with_errors` in slice 3), the item shows `not_assessed`, and the run can be re-run from its failed steps using stored results. |
| 19 | A run is cancellable between steps, and between an agent step's turns. |
| 20 | Every run has a token budget and every agent step a turn limit, set in the definition and capped by settings. Article text, catalog content and tool results are untrusted inside prompts. |
| 21 | Author and run-starter are plain strings supplied by the host. No permission model in v1. |
| 22 | Technique and behaviour extraction is a new skill used only by workflows. The profile-driven extraction and stored observables are unchanged. |
| 23 | The assistant is narrow: it drafts or edits skill and workflow definitions through a registered tool set. This repository gets a minimal chat panel to exercise those tools, not a second assistant product. |
| 24 | Before the canvas exists, authoring is a library page with a validated JSON editor and a read-only graph (React Flow, `@xyflow/react`). |

## Boundaries

```
api/workflow_engine/     Portable. Imports nothing from app/ (enforced by a test).
  definitions            Document models, validation, published JSON Schema
  store                  Tables, queue claim per database, SQL scripts
  runner                 claim_and_run_next(), step execution, budgets, cancel
  registry               Tool and skill registration
  ports                  The interfaces below
  assistant_tools        Tool set an assistant registers
  PORTING.md             Created in slice 1; travels with the folder
api/app/workflows/       This platform's adapters, tools, router, seeds
ui/src/workflows/        Library, run page, graph view, later the canvas
```

The engine reaches its host only through these interfaces. Each has a local implementation here and needs an adapter in
the enterprise.

| Interface | Purpose | Here | Enterprise adapter |
| --- | --- | --- | --- |
| `ModelClient` | Structured output; tool calling from slice 6; tier to model mapping | Wraps `app/llm` | Foundry endpoint |
| `CatalogProvider` | `by_technique(ids)` and `search(text, limit)` returning catalog hits (current ATT&CK ids compared) | Synthetic JSON file | The catalog JSON |
| `DraftSink` (host-side since slice 4, not an engine port) | Receives a drafted rule with its run and behaviour references | Existing review queue | Wherever the enterprise reviews new rules |
| `Identity` | Returns the current author or run-starter string | Fixed local value | Signed-in user |
| Assistant tool set | Functions with JSON schemas: list tools and skills, get schema, validate a definition, save a draft | An agent step on the worker (seeded `assistant` workflow) behind `/library/assistant` | Registered in the existing assistant |

`DraftSink` was not discussed in the planning session. It follows from decision 6 and the fact that the enterprise has
its own rule review path. Slice 4 made it a host interface (`app/workflows/drafts.py`) rather than an engine port:
drafting needs pySigma, which the engine never imports (see "Slice 4 notes").

## Catalog entry

One language per entry. `query_language` is `kql` or `xql`.

```json
{
  "id": "DET-0142",
  "title": "PowerShell download cradle",
  "attack": { "tactics": ["execution"], "techniques": ["T1059.001"] },
  "query_language": "kql",
  "query": "DeviceProcessEvents | where ...",
  "severity": "high"
}
```

The real field names may differ. The enterprise `CatalogProvider` maps them onto this shape; nothing else in the engine
reads catalog fields.

## Definition format

One JSON document per version, validated on save. The same JSON Schema serves the editor, the assistant and the git
export. Inputs are wired by reference to the run input or to earlier step outputs. Validation rejects unknown tools and
skills, references to steps that do not come earlier, type mismatches between an output schema and the input it feeds,
and limits above the platform maximums.

A skill:

```json
{
  "kind": "skill",
  "slug": "judge-coverage",
  "instructions": "…",
  "input_schema": { "…": "JSON Schema" },
  "output_schema": { "…": "JSON Schema" },
  "allowed_tools": [],
  "model_tier": "strong",
  "limits": { "max_output_tokens": 3000 }
}
```

An agent skill lists its tools and adds `"max_turns"` and `"max_step_tokens"` to `limits` (see "Slice 6 notes"); a
workflow runs it with a step of `"type": "agent"`.

The coverage workflow (illustrative; slice 1 fixed the exact field names, and slice 4 replaced the `draft` step with
a separate drafting loop after the report, see "Slice 4 notes"; the seeded definition is
`api/app/workflows/seed/article-coverage.workflow.json`):

```json
{
  "kind": "workflow",
  "slug": "article-coverage",
  "trigger": { "type": "manual" },
  "inputs": [ { "name": "article_id", "type": "integer" } ],
  "limits": { "token_budget": 400000 },
  "steps": [
    { "id": "article", "type": "tool", "tool": "get_article",
      "input": { "article_id": "$input.article_id" } },
    { "id": "understand", "type": "skill", "skill": "extract-behaviours",
      "input": { "article": "$steps.article.output" } },
    { "id": "assess", "type": "for_each", "items": "$steps.understand.output.behaviours",
      "steps": [
        { "id": "candidates", "type": "tool", "tool": "catalog_candidates",
          "input": { "techniques": "$item.techniques", "text": "$item.summary" } },
        { "id": "judge", "type": "skill", "skill": "judge-coverage",
          "input": { "behaviour": "$item", "candidates": "$steps.candidates.output" } },
        { "id": "draft", "type": "tool", "tool": "draft_sigma_rule",
          "when": { "value": "$steps.judge.output.verdict", "not_in": ["covered"] },
          "input": { "behaviour": "$item", "partial_rules": "$steps.judge.output.rules" } }
      ] }
  ]
}
```

## Storage

| Table | Holds |
| --- | --- |
| `wf_definitions` | `kind` (skill or workflow), `slug`, name |
| `wf_definition_versions` | Immutable document, version number, author, created time |
| `wf_runs` | Pinned workflow version, input, status, started by, claimed by, heartbeat, tokens used, budget, cancel requested, error |
| `wf_step_results` | Run, step id, item key (for `for_each`), status, output, error, model, tokens, an agent step's trace (turns and tool calls) |
| `wf_trigger_fires` | One firing of a workflow's trigger (slice 9): workflow, trigger type, key (`article:<id>`, `schedule:<date>`), outcome (`queued`, `deferred`, `skipped`), the run, why not. Unique on workflow and key |
| `wf_drafts` | A definition the assistant proposed: kind, slug, name, document, note, author, the version it would replace, the run that saved it. Never runnable, never a version |

Run statuses: `queued`, `running`, `succeeded`, `partially_succeeded`, `failed`, `cancelled`. A run pins the versions
of its workflow and of every skill it uses at queue time.

The queue claim is the one database-specific statement: `FOR UPDATE SKIP LOCKED` on PostgreSQL,
`WITH (UPDLOCK, READPAST, ROWLOCK)` on SQL Server. JSON is stored through SQLAlchemy's generic `JSON` type and never
queried by path in SQL.

## Slices

Each slice ends in something that runs. Every slice also meets the checks under "Keeping the handoff current".

1. **Engine core.** Definition models and validation, published JSON Schema, tables, runner, tool registry, between-step
   cancel, token accounting. A SQL Server container is added to compose for tests only.
   - A two-step workflow of trivial tools runs to `succeeded` through the existing worker.
   - Invalid definitions are rejected with per-field errors.
   - Store tests pass on PostgreSQL and SQL Server, including two runners never claiming the same run.
   - A test fails if `workflow_engine` imports from `app`.
   - `PORTING.md` exists and the SQL scripts are generated.
2. **Behaviours and catalog.** `extract-behaviours` skill (behaviours with quote and technique ids, quotes verified
   against the article text); a synthetic catalog of about 40 entries in KQL and XQL; `CatalogProvider` and the
   `catalog_candidates` tool.
   - Behaviours whose quote is not in the article are dropped and counted.
   - Search by technique matches sub-techniques to their parent and the reverse, and says which.
3. **Coverage workflow and run page.** `judge-coverage` skill, `for_each`, `condition`, partial failure, re-run from
   failed steps. A run page with the behaviour-by-rule table and the technique roll-up. An evaluation set: a few
   synthetic articles with expected verdicts, run on demand with a real model, reporting agreement.
   - A run on a synthetic article shows every behaviour with a verdict, its evidence rules and a reason per rule.
   - One failing judge call yields `not_assessed` for that behaviour and `partially_succeeded` for the run.
   - A run stops when its token budget is spent and says so.
4. **Gap drafts.** `draft_sigma_rule`, `validate_sigma` and `convert_to_kql` tools wrapping existing code; `DraftSink`
   writing to the review queue with a link back to the run and behaviour. Drafts carry `attack.tXXXX` tags.
   - Drafts exist only for `partially_covered` and `not_covered` behaviours.
   - A draft appears in Review as pending, never approved.
   - First trace how `DetectionRule` depends on `pipeline_runs`; the link to a workflow run may need a migration.
5. **Library and graph.** A library page listing skills and workflows with versions; validated JSON editor; read-only
   graph. Apply the `design-ui` skill and consult `ui-designer` (new multi-screen flow).
   - Saving creates a new version; earlier versions stay runnable and viewable.
   - Validation errors appear on the field that caused them.
6. **Agent step.** Tool-calling method on `LLMClient`, the engine's loop with turn and token limits, an
   OpenAI-compatible provider, and the `agent` step type.
   - The coverage workflow runs unchanged on both providers.
   - An agent step cannot call a tool outside its allowed list and stops at its turn limit.
   - The evaluation set compares the agent judge with the fixed judge.
7. **Assistant tool set.** The functions in `assistant_tools` and a minimal chat panel that uses them.
   - Asked for a workflow, the assistant returns a definition that validates and opens in the editor as a draft.
   - It can only save drafts; it cannot run workflows.
8. **Canvas.** Drag-and-drop editing over the same document. Consult `ui-designer` first. See "Slice 8 notes".
9. **Triggers and export.** New-article trigger (reusing the priority gate and a daily cap), schedules, and a
   deterministic export of definitions to files, modelled on `sync-rules`.

The original goal (coverage from an article, with suggested rules) is complete at slice 4.

## Slice 1 notes

- **Built.** `api/workflow_engine/` (definitions, validation, registry, store, runner, generate, tests, PORTING.md);
  `api/app/workflows/` (the `get_article` tool, caps and identity from settings, routes); migration 0011; the worker
  runs one pipeline run and one workflow run per pass, so neither queue starves the other.
- **API.** `GET /api/workflow-schema`, `GET /api/workflows`, `GET|PUT /api/workflows/{slug}` (201 new version, 200
  identical, 422 per-field errors, 409 concurrent save), `POST /api/workflows/{slug}/runs` (202),
  `GET /api/workflow-runs/{id}`, `POST /api/workflow-runs/{id}/cancel` (409 once finished).
- **Format as built.** Only `tool` steps so far. Workflow inputs are a list of `{name, type, description, required}`
  with scalar, `array` or `object` types, not free JSON Schema: run input is checked strictly against it without a
  JSON Schema library. Validation checks types where both ends are known, including Optional outputs and inputs
  (`null`) fed to required fields. References are recognised only as whole top-level input values.
- **Found while building.** SQLAlchemy silently drops `with_for_update(skip_locked=True)` (and plain
  `with_for_update`) on SQL Server, so the claim carries an explicit SQL Server hint and cancel uses conditional
  updates. `tests/test_store.py` fails on SQL Server without the hint (checked by removing it).
- **Token accounting** is per step (tools call `context.record_tokens`). The budget is checked before each step, so a
  step can overshoot it; skill steps in slice 3 will pass the remaining budget to the model call as a ceiling.
- **No heartbeat inside a step yet.** A step longer than `RUN_STALE_AFTER_SECONDS` would be failed as stalled. Revisit
  with model-calling steps in slice 2.
- **Settings.** `WORKFLOW_MAX_TOKEN_BUDGET` (1,000,000) and `WORKFLOW_MAX_STEPS` (50).
- **Hardening from review.**
  - The engine's tests build their tables from the published `sql/` scripts, so those are what is tested. The SQL
    Server script had been generated with the deprecated `NTEXT`, because an offline dialect can't detect the
    server version.
  - Runner liveness is an optional host function (`RunnerSettings.is_alive`). Here it reads `worker_heartbeats`, so
    a dead worker's workflow run is failed by the next worker, or cancelled, at once, as pipeline runs are.
  - Steps still `running` in a run that has ended are marked failed. Run writes require both `running` status and
    ownership by the claiming runner.
  - Text columns are `NVARCHAR` on SQL Server (no implicit conversion against the driver's parameters), and names
    are checked in UTF-16 units. The SQL Server tests run with `READ_COMMITTED_SNAPSHOT ON`, as Azure SQL does.
  - `WORKFLOW_TEST_BACKENDS` lets a SQL Server-only host run the engine's tests.
  - The token budget is at least 1. Only real slug or version collisions are 409s.
  - The schema route lives outside `/api/workflows/`, so it can't hide a workflow with the slug `schema`.

## Slice 2 notes

- **Skills are definitions.** `kind: "skill"` documents (instructions, `input_schema`, `output_schema`, `model_tier`,
  `limits.max_output_tokens`, `allowed_tools` empty until slice 6), versioned like workflows; `PUT|GET /api/skills`.
  A `skill` step calls one; a run pins the latest version of each skill when queued (`wf_runs.skill_versions`), and
  each step records the model that served it (`wf_step_results.model`). Migration 0012.
- **Schemas** are a JSON Schema subset (object, array, string, integer, number, boolean, with enum, pattern and
  length and range bounds), checked on save and turned into pydantic models, so no JSON Schema library is needed and
  every provider's structured output can take them.
- **Prompt framing** is the engine's: a fixed preamble before the skill's instructions, input as JSON in `<input>`
  with `<` escaped. A real run on a synthetic article with an embedded "ignore previous instructions" line ignored it.
- **Built-in tools** (engine): `verify_quotes` reuses the pipeline's quote matcher, now `workflow_engine/quotes.py`;
  `check_techniques` uses MITRE ATT&CK data trimmed from mitre/cti at a pinned commit (`workflow_engine/attack/`,
  notice in `THIRD_PARTY_NOTICES.md`); `catalog_candidates` searches the catalog by technique (exact, parent,
  sub-technique) and by text.
- **Found while building.** MITRE has renumbered techniques: T1562.001 is now T1685 and T1070.001 is T1685.005. A
  catalog tagged over years holds old ids while a model may emit new ones (or the reverse), which would read as
  false gaps. `check_techniques` replaces revoked ids with their successor, and catalog technique search compares
  current ids on both sides. The synthetic catalog keeps old ids on purpose to exercise this.
- **App side.** `app/workflows/model.py` (tiers to `WORKFLOW_FAST_MODEL`/`WORKFLOW_STRONG_MODEL`, refusal fallbacks
  on), `WORKFLOW_CATALOG_PATH` (40-entry synthetic catalog, 30 KQL and 10 XQL), `get_article` capped at the
  pipeline's 100,000 characters, and `cli seed-workflows` (also in the compose migrate job), which adds the
  `extract-behaviours` skill and `article-behaviours` workflow only when missing.
- **Real run** (`api/tests/fixtures/articles/lantern-intrusion.txt`, Opus): 14 behaviours, every quote verified, two
  revoked ids replaced, 4,182 tokens, about 15 s.
- **Not done here.** Text search is token overlap on titles and queries; good enough to surface candidates for the
  slice 3 judge, not a ranking anyone should read on its own.
- **Still no heartbeat inside a step** (slice 1 notes). A skill step is one model call: `LLM_TIMEOUT_SECONDS` (300)
  times the SDK's 3 attempts stays well under `RUN_STALE_AFTER_SECONDS` (1800). Revisit with agent steps (slice 6),
  which make several calls per step.
- **Budget semantics.** A skill's reply is capped at the remaining budget but its input is not, so a run can end
  above its budget by up to one step's input; the check before each step stops it there.
- **Hardening from review.**
  - Revocation chains are followed to the end (T1150 to T1547.011 to T1647), with a test that every id the shipped
    data calls active really is.
  - Skill schemas: patterns are compiled with pydantic's own engine (no look-around or backreferences); list-valued
    `type`, non-string `required` entries, and `enum` combined with string bounds are field errors, not crashes.
    `validate_skill` builds the models before saving.
  - Tokens billed for an unusable reply (refusal, token limit, wrong shape) now count: `LLMError.usage` in the
    Anthropic adapter, `ModelError(input_tokens, output_tokens)` in the engine.
  - `&` is escaped too, so article text already containing `&lt;` survives; quotes are tried as given and unescaped.
  - Catalog search compares current ids by default; search tokens drop surrounding punctuation; the text-match
    limit applies after technique matches are removed.
  - `seed-workflows` reports a definition that no longer validates instead of failing the migrate job.
  - The skill document's JSON Schema is published (`schema/skill-v1.schema.json`, `GET /api/skill-schema`).

## Slice 3 notes

- **Control flow.** `for_each` (`items`, `max_items` default 50, platform cap 100, tool and skill sub-steps, no
  nesting) and `when` on tool and skill steps. `when` is structured (`{"value": ref, "in": [...]}` or `"not_in"`), not
  the expression string sketched under "Definition format": nothing to parse, and validation can check the reference.
  Step ids are unique across the whole workflow. A skipped step's output is `null`, so references to it are nullable
  for type checks.
- **`partially_succeeded`** replaces `succeeded_with_errors` (decision 18): the status columns are indexed
  `Unicode(20)`, and the longer name doesn't fit. Steps can also be `skipped` or `partially_succeeded`.
- **Re-run** (`POST /api/workflow-runs/{id}/rerun`, migration 0013 adds `wf_runs.rerun_of` and
  `wf_step_results.reused_from`): same version, input and skill versions, fresh budget. Succeeded and skipped results
  are copied (no tokens); once one step executes again, every later step at that level, or later in the same item,
  does too. A re-run of a re-run works the same way.
- **`coverage_report`** (engine tool) checks the judge rather than trusting it: cited rules it wasn't shown are
  dropped, verdicts the remaining rules don't support are lowered (both shown on the run page), and failed items are
  `not_assessed`. Techniques roll up from behaviours.
- **`judge-coverage`** (strong tier, 3,000 output tokens) reads each candidate's query, not its title. Candidates come
  from `catalog_candidates`: at most 40 technique matches (closest first; new `technique_limit`) and 8 text matches,
  within the judge's 60. A broad technique in a real catalog would otherwise exceed that and fail every judge call.
- **Evaluation set.** 22 cases over two synthetic articles (`lantern-intrusion.txt`, `copper-kite.txt`) with expected
  verdicts decided by reading each candidate's query, in `app/workflows/eval/coverage-cases.json`. `cli eval-coverage`
  queues one `coverage-eval` run (catalog search, judge, report per case) and scores it; tests check every quote is in
  its article and every expected rule is among the candidates the judge would see. First real run (run 4,
  `claude-opus-5-5`): 22 of 22 agreed and every expected rule was cited, with no verdict lowered and no rule dropped;
  64,934 tokens, about 2 minutes. The set is small and written alongside the judge, so 100% says the judge reads
  queries as intended, not that it is right on a real catalog: write enterprise cases before trusting it there.
- **Run page** (`ui/src/workflows/`): `/workflow-runs/:id`, gaps first by behaviour or by technique (`?by=technique`),
  progress while judging, Retry failed steps or Resume, and a coverage line on the article page that starts a check.
  The engine clears `current_step` when a run ends, so the page reads where a run stopped from its failed step or
  the step its error names.
- **Local check without a model.** A worker with `LLM_PROVIDER=offline` fails a coverage run at `extract` with the
  explanation, and a retry reuses `article` from the failed run (`reused_from`), at no cost.

## Slice 4 notes

- **`DraftSink` is the host's**, in `app/workflows/drafts.py`, not an engine port: drafting needs pySigma. `submit`
  is idempotent on the draft's key and `find` looks one up; `ReviewQueueSink` writes a `pending_review` rule with its
  converted Defender KQL and flags near-duplicates (`mark_duplicates`). It never approves, writes `rules/` or pushes.
- **Rule origin** (migration 0014): `detection_rules.run_id` is nullable, and a rule comes from exactly one of a
  pipeline run or a workflow run (`workflow_run_id`, check `ck_detection_rules_one_origin`). A drafted rule also keeps
  its `behaviour` (index, summary, quote, techniques, platform, verdict, reason) and a unique `draft_key`. The rule
  API returns `workflow_run_id` and `behaviour`; `.meta.json` from `sync-rules` gains a `workflow` block for drafted
  rules only, so pipeline rules' files are unchanged. The article status and the dashboard funnel stay pipeline-only.
- **Drafting runs after the report**, in a second `for_each` over its behaviours (the report is where verdicts are
  checked and lowered, so a judge's unsupported `covered` never skips a gap): `existing` (`find_draft`), `write`
  (`draft-sigma-rule` skill, strong tier, 4,000 output tokens), `check` (`validate_sigma`), `fix` (the same skill
  with the rule and its errors, only when invalid) and `save` (`draft_sigma_rule`). A draft that is still invalid is
  reported (`outcome: invalid`) and not saved; it doesn't fail the item.
- **Tags and metadata are the platform's.** `draft_sigma_rule` sets id, status `experimental`, date, the article as
  reference and the behaviour's ATT&CK ids as `attack.tNNNN` tags (revoked ids become their successor), replacing any
  technique tags the model wrote and keeping its tactic tags. Validation is the pipeline's (`validate_draft` in
  `app/detection/rules.py`, which `rule_generation` now uses too).
- **Re-runs.** The draft key is the first run of the re-run chain, the article and the behaviour's index, so one
  chain drafts at most one rule per behaviour. A re-run executes every step after the first one it runs again, which
  would redraft every gap; `find_draft` gates the skill steps so it pays only for gaps without a draft, and
  `draft_sigma_rule` returns the chain's earlier rule before looking at a new draft. The gate relies on a new engine
  rule: a run can be re-run only once (`NotRerunnable` names its re-run; the run page hides Retry on a run that has a
  newer one), so each re-run's lookup sees what the one before it drafted. A fresh coverage run of the same article
  drafts again; dedup flags the near-duplicates.
- **Escapes.** The engine escapes `&` and `<` in skill input, and a model may copy `&amp;` into the rule, which would
  then never match. The drafting tools unescape the Sigma before validating, as the pipeline does.
- **A draft still invalid after its repair** is reported on the run page and not saved; the item succeeds, so Retry
  doesn't try it again. A new coverage run does.
- **Known gap.** A drafted rule's `.meta.json` names its coverage run but not the model; the run's `write` and `fix`
  steps record it.
- **No model fallback for KQL.** `convert_to_kql` and the saved rule's query are pySigma conversions only; a rule that
  doesn't convert shows the error in Review, where the reviewer can write the KQL.
- **UI.** The run page shows each gap's draft with its current review status (or why there is none), a line counting
  drafted gaps with a link to the article's Rules view, and progress while drafting. The article's Rules view groups
  drafted rules under their coverage run, and each card says which gap it fills. The review queue names the coverage
  run.
- **Existing installs.** `seed-workflows` adds `draft-sigma-rule` but never versions an existing workflow, so an
  installation seeded before slice 4 keeps the old `article-coverage` until someone saves the seeded document again
  (`PUT /api/workflows/article-coverage`).

## Slice 5 notes

- **Routes.** `/library` (`?q=` filters both tables), `/library/{workflows|skills}/:slug` with `/versions/:n` for an
  earlier version and `?view=` (workflow: `graph`, `json`, `runs`, `history`; skill: `overview`, `json`, `history`),
  `.../edit` (`?from=N` edits from an earlier version) and `/library/new/{workflow|skill}`. The API adds
  `GET /api/{workflows|skills}/{slug}/versions[/{n}]` (`store.definition_versions`, `store.definition_version`), and
  the list responses carry what the tables show: description, author, inputs, step and loop counts, a skill's tier
  and the workflows whose latest version uses it. A stored document that no longer validates is still listed,
  without those details.
- **Earlier versions run with the latest skills.** A run pins the latest version of each skill, as before. Run
  always sends the version on screen, so a version saved meanwhile is never run unseen.
  `POST /api/workflows/{slug}/runs` takes `version`, and every run is first checked with `validate_workflow` against
  the current skills and tools (caps unlimited; the budget is still capped when queueing): a version that no longer
  fits is refused with a 409 and the reasons, instead of failing part way. Pinning old skill versions per workflow
  version was rejected: it would run prompts nobody maintains any more.
- **The editor is a textarea**, not a code-editor dependency. Save checks JSON syntax locally (the line is selected),
  then `PUT`s; the API's `field.path: message` errors are placed on their line by `jsonLocate.ts` (a strict scan
  that records each value's offset by path; a missing key points at its parent and says "(missing)"), and the path
  is described by step (`assess › judge › input.candidates`). A skill's instructions get their own text box, so
  prose isn't edited as an escaped JSON string. An unchanged save says so and creates no version (the store's
  existing behaviour). There is no `base_version` check: two people saving at once both get versions, and the
  notice says when another version was saved in between. Leaving an unsaved edit asks first (in-app links, browser Back and
  Forward, and `beforeunload`). Editing from an earlier version can save it unchanged, which restores it as the
  newest version.
- **Graph.** `graph.ts` lays out the document as one column in execution order, with `for_each` steps as groups
  around their sub-steps; only `$steps` references become edges (adjacent steps straight, others routed down the
  right in offset lanes), and an edge used only by a `when` is dashed and labelled. `WorkflowGraph.tsx` draws it with
  `@xyflow/react` at a fixed scale with no pan, zoom, drag or connect, and is the only file importing it (a lazily
  loaded chunk, about 87 kB gzipped). Nodes are focusable and selecting one shows its inputs, with each `$steps`
  source a button that selects that step. The editor shows the same graph beside the text at 1200 px and wider, with
  the steps that have problems marked. `GraphBoundary` keeps a graph failure (a half-edited document with fields of
  the wrong type, or the chunk failing to load) inside the graph, so it never unmounts the page or an unsaved edit.
  The graph has a fixed width and scrolls sideways where the column is narrower.
- **Runs of other workflows.** The run page titles a run that isn't the coverage check by its workflow and shows its
  last step's output; every run links to the workflow version it ran.
- **UI tests** use a copy of the seeded `article-coverage` document (`ui/src/workflows/fixtures/`), because Vite
  can't import from outside `ui/`. Update it when the seed changes shape. jsdom gets `ResizeObserver` and
  `DOMMatrixReadOnly` stubs (`src/test/setup.ts`) for React Flow.

## Slice 6 notes

- **An agent is a skill with tools.** A skill that lists `allowed_tools` must set `limits.max_turns` (2 to
  `WORKFLOW_MAX_TURNS`, default cap 10) and `limits.max_step_tokens`; a skill without tools may set neither, so
  existing skill documents are unchanged. A workflow runs it with an `agent` step (same fields as a skill step);
  validation refuses a skill step naming an agent skill and the reverse, so a reader of the document always knows
  which steps loop. Tools are opt-in for agents (`registry.tool(..., for_agents=True)`): the read-only checks and
  searches (`verify_quotes`, `check_techniques`, `catalog_candidates`, `get_article`, `validate_sigma`,
  `convert_to_kql`) are; `draft_sigma_rule` (writes to the review queue), `find_draft` and `coverage_report` are not.
- **The loop** is `workflow_engine/agent.py`. One tool call per turn (`disable_parallel_tool_use` on Anthropic,
  `parallel_tool_calls: false` on OpenAI), so the trace reads as a sequence and the limits are checked before each
  call. Refused tools, invalid arguments and `ToolError`s go back to the model as errors; only an unexpected
  exception in a tool fails the step. Results go back escaped inside `<tool_result>` tags. Every turn's tokens count
  against the step limit (fails the step or item) and the run budget (stops the run).
- **Finishing with structured output, not a "final answer" tool.** The plan was to force a `final_answer` tool on
  the last turn. Claude Opus 5.5 and Sonnet 5.5 reject forced tool choice (`any` or a named tool) with a 400, so each
  turn instead offers the tools with tool choice `auto` and asks for the skill's output schema as structured output;
  the model either calls a tool or answers. The last allowed turn sets tool choice `none` (the tools are still sent:
  Anthropic needs their definitions to read the calls already in the conversation). A step therefore never makes more
  than `max_turns` model calls, and a tool call on the last turn is an error.
- **Liveness inside a step** (open since slice 2): before each turn the runner checks the claim and the cancel flag
  and writes the run's heartbeat, so a long agent step isn't failed as stalled and a cancel stops it after the
  current turn.
- **Trace.** `wf_step_results.trace` (migration 0015) holds `turns`, why the loop stopped and each call with its
  arguments, status and output or error, on failure too; a `for_each` item carries its agent sub-steps' traces under
  `traces`. A re-run copies a succeeded agent step with its trace. `coverage_report` treats the rules an agent judge's
  own successful searches returned as shown to it, so it can cite them.
- **Providers.** `LLM_PROVIDER=openai` builds `OpenAILLMClient` (`app/llm/openai_client.py`, the official `openai`
  SDK) for Azure AI Foundry or any OpenAI v1 endpoint: Chat Completions (Foundry's v1 endpoint and gateways speak it;
  the cost is that a reasoning model's hidden reasoning isn't carried between turns), strict `json_schema` output from
  the SDK's own `to_strict_json_schema` (a test converts every schema the app asks for and checks it is strict),
  `max_completion_tokens`, `reasoning_effort` unless `OPENAI_REASONING_EFFORT=false`, and Azure content filtering
  reported as a refusal. There is no refusal fallback on this provider. The model settings must name deployments; the
  worker refuses to start while they still name Claude models. API keys only.
- **"Unchanged on both providers"** is shown by `tests/test_workflow_providers.py`: the real worker runs the seeded
  `article-coverage` (and an agent step) through each real client class against hand-written responses in each API's
  shape. It has
  not run against a real Foundry deployment; that is an open fact below.
- **Agent judge.** `judge-coverage-agent` (seeded) is `judge-coverage` with `catalog_candidates`, 6 turns and 40,000
  tokens per behaviour, told to search by what the quote names before answering `not_covered` or
  `partially_covered`. `cli eval-coverage --judge agent` runs it as `coverage-eval-agent`; `--judge both` queues both
  and prints agreement and tokens side by side with the cases they judged differently. `coverage-eval` itself is
  unchanged. The seeded `article-coverage` keeps the fixed judge (decision 14) until a comparison favours the agent.
  First real comparison (2026-12-03, Opus 5.5, all 22 cases): both judges agreed with 21 of 22 and gave every case the
  same verdict; the agent used 155,039 tokens to the fixed judge's 64,621. It searched in 6 cases (two searches each,
  three turns) and answered at once in 16; a case used at most 19,424 tokens, so the step limit is 40,000 (22 × 40,000
  fits the 1,000,000 budget; a test keeps it so). On this catalog the extra searches bought nothing, so
  `article-coverage` keeps the fixed judge. Both judges miss `copper-mshta-local` the same way: they cite DET-0003 as
  partial while their reason says no rule fires.
  Agent turns have no refusal fallback on either provider (the Anthropic fallback is wired for single structured
  calls only), so a refused case is `not_assessed` for the agent where the fixed judge may still answer; the
  comparison reports such cases separately.
- **UI.** Agent steps are their own node kind in the graph; the step panel says what the skill may call and its
  limits; the skill page and library list mark agent skills. The run page lists an agent judge's tool calls in each
  behaviour's details, with refused and failed calls in words.

## Slice 7 notes

- **The tool set** is `workflow_engine/assistant_tools.py`: `list_tools`, `list_definitions`, `get_definition`,
  `get_definition_schema`, `validate_definition` and `save_draft`, each a plain function of an `AssistantContext`
  and a pydantic input, so an enterprise assistant registers `assistant_tool_specs()` and calls them directly. Nothing
  in it queues, runs, cancels or saves a version; a test reads the module's source to keep it so.
- **Drafts** are an engine table, `wf_drafts` (migration 0016), not versions: the library, runs and `latest_version`
  never see them. `save_draft` validates exactly as saving does and refuses an invalid document with every problem, so
  the model corrects it and calls again. A draft records `base_version`, the latest saved version when it was made:
  saving a draft replaces the whole document, so the editor warns when a later version would lose its changes. A
  workflow draft validates against saved skills only, so a workflow that needs a new skill is two exchanges: the skill
  draft, saved by a person, then the workflow. The seeded instructions say so.
- **The chat runs on the worker.** A message queues a run of the seeded `assistant` workflow: one agent step running
  the `assistant` skill (strong tier, the six tools only, 10 turns, 150,000 tokens for the step and the run), so the
  API still never calls a model; the assistant page lists each reply's tool calls. An agent pays for every tool result
  again on each later turn, so `list_tools` gives names and descriptions, and schemas only for the tools named. `register_assistant_tools` registers the six `for_agents`; a draft
  records its run and is authored by the run's `started_by`. The browser keeps the conversation (session storage) and
  sends the last 10 messages of exchanges that got a reply; `POST /api/assistant/messages` caps them at
  `ASSISTANT_MAX_MESSAGES_PER_DAY` (default 20, raised to 60 on 2026-12-10, 0 = off; `app/workflows/assistant_cap.py`), which also applies to runs
  of `assistant` started from the library and to re-runs. It queues through the same path as the library's Run
  (`queue_version`), so a message is refused with 409 when the workflow isn't seeded or no longer fits its skill.
- **UI.** `/library/assistant` (from the library's "Ask the assistant"): labelled turns, one reply at a time, each
  reply a panel with its drafts ("New" or "Edits vN", or a warning when a later version was saved), a run receipt
  linking to the run page, and its tool calls folded away. A failed or cancelled reply still lists drafts it saved and
  offers Send again, which keeps the failed exchange (it is never sent as history). "Open in editor" goes to `/library/new/{kind}?draft=ID` or `/library/{kind}s/:slug/edit?draft=ID`:
  the latest version stays the base and the draft is the unsaved edit, so Save makes the version and leaving asks.
  The diff against the base version came later ("After the slices").
- **Measured:** `list_tools` returns about 3,700 characters with this repository's tools (20,700 with every schema),
  two named tools about 2,700, the workflow schema 6,200. Not yet tried with a real model.
- **Since then:** the assistant asks when a request is unclear instead of drafting on an assumption, its output
  carries `needs_answer`, and a seventh tool, `request_tool`, files the specification of a missing tool as a
  `tool_request` row in `wf_drafts` (decision 4 holds: no code is supplied by a definition or a request); see
  [assistant-authoring.md](assistant-authoring.md).

## Slice 8 notes

- **Design** (from `ui-designer`): the canvas is the workflow editor's default view, `?view=canvas|json` on the same
  routes; the skill editor is unchanged. Both views edit one value, the editor's JSON text: every canvas action parses
  it, changes the document (`canvasEdit.ts`, pure, each edit returns a new document) and writes it back formatted, so
  dirty tracking, the leave guard, Save, drafts and `?from=` work as before, and the views can't drift. The cost is
  that a canvas edit reformats hand-written JSON (said beside the text box). The canvas works only on text that
  parses; otherwise it says which line and links to it. Switching view keeps the editor mounted (`App.tsx` keys it on
  the query without `view`, and `navigate(..., { stays: true })` skips the leave guard). No layout positions are
  stored: order is execution order and scope, and positions would be noise in every version, the slice 9 export and
  what the assistant writes.
- **Drag and drop means order.** The column (`graph.ts` with `slots`) has an insertion slot, a real button, before
  the first step, after each step and inside each `for_each`; a slot opens the Add step chooser (tools, skills, agent
  skills and, at the top level, for each; a filter) in the inspector's place, and the new step is inserted unwired
  with an id made from its tool or skill and selected. Dragging a step drops it on the nearest slot it may take
  (`nearestSlot`; a `for_each` never goes into one, and a loop's last sub-step can't leave it); the layout follows the
  new order and nodes never keep a free position. Keyboard: Alt+Up and Alt+Down on a focused step, and Move up, Move
  down and Move to (every slot, by name) in the inspector. `places()` in `canvasEdit.ts` owns the slots for all three.
- **Wiring is a source picker per input, not edge dragging** (a reference carries a path, and `$input`, `$item` and
  literals have no node). Inputs come from the tool's or skill's input schema, required first; Source is a run input,
  the item (inside a loop), an earlier step in scope, a fixed value edited by its type (`$` escaped as `$$`) or the
  raw value as text; Field lists the source's output fields two levels deep with types, noting a type that differs.
  Output schemas come from `GET /api/tools` (new: name, description, `for_agents`, both JSON Schemas, from the
  workflow registry), skill documents, and the fixed `for_each` output shape; `$item` is the `items` schema of the
  list it runs over. `when` offers the source field's `enum` as checkboxes. Inputs the schema doesn't declare are
  listed with Remove. Edges stay a read-out.
- **References** follow a rename (step ids: `$steps.<id>.output[...]` in inputs, `when` and `items`; run inputs:
  `$input.<name>`), only as whole values, as the engine reads them. A delete leaves references alone and says which
  steps still read the step; a move is never blocked. Local checks in the browser (`wiringNotes`: not wired but
  required, a source that doesn't run before the step, `$item` outside a loop, an unknown run input) show as
  "Check:" under the field, never block Save, and the API stays the authority.
- **Problems** from a 422 are keyed to the step id in the document that was sent (`splitStepPath`), so after later
  moves they stay on their step: on its node, under the field in the inspector, and in the problems panel with Show
  step (and a line link, re-derived from where the step is now). **Check** (`POST /api/workflows/{slug}/validate`,
  new) returns what saving would, without saving. Undo and Redo (buttons, Ctrl+Z, Ctrl+Shift+Z outside text fields)
  are a stack of texts, one per canvas edit; typing in the JSON view clears it.
- **After review:** a parsed document the canvas can't walk (`"steps": {}`, say) is sent to the JSON view
  (`canvasCanEdit`), with a boundary round the canvas as well, so the edit is never lost. A drop on a step's own slots,
  or a click that moves a few pixels (`nodeDragThreshold` 5), moves nothing. A loop's only sub-step is offered no
  place outside it. A problem on a removed step says "(removed)" and has no line link; a rename carries its problems
  to the new id. Renaming a sub-step warns about steps that read the loop's output, whose items name outputs by
  sub-step id (`coverage_report` reads `candidates` and `judge` that way unless its `candidates_step`/`judge_step`
  say otherwise); no reference can be rewritten for that. Ctrl+Z and Ctrl+Shift+Z listen on the page while the canvas
  shows. The catalog (tools, skills) is fetched again each time the canvas view opens.
- **Tests** select nodes by keyboard: a pointer press on a draggable node starts d3-drag, which jsdom's events can't
  drive. Pointer dragging is therefore checked only through `nearestSlot` and by hand. Slots set `pointer-events:
  all` themselves, as React Flow turns them off on nodes that are neither selectable nor draggable.
- **Deferred:** "pick mode" (clicking a node to fill a source picker), dragging from a palette, connecting by
  dragging edges, pan and zoom, multi-select and copy, editing skills from the canvas, and auto-wiring. (A diff
  against the base version came later: "After the slices".)

## Slice 9 notes

- **Format.** `trigger` is a union on `type`: `manual` (unchanged, so every stored document and seed is byte-identical),
  `{"type": "new_article", "input": "<integer input>"}` and `{"type": "schedule", "daily_at": "HH:MM", "input": {...}}`
  (UTC). Validation: a new-article input must be an integer input and no other input may be required; a schedule's
  input is checked as a run's would be. No profile in the new-article trigger (profiles are this app's; one can be
  added later without breaking documents). Daily only: cron needs a parser nobody has asked for. Only the latest
  version's trigger is live, so saving a manual version turns triggering off.
- **Firing** is the engine's (`workflow_engine/triggers.py`); **when** is the host's. A fire is a row in
  `wf_trigger_fires` (migration 0017) unique on workflow and key, whatever its outcome, so the same article or day
  never queues a workflow twice on either database; no advisory lock and no column on `wf_runs` (a run's trigger is
  found through the fire; `started_by` is `"trigger"`). The cap is per workflow per UTC day
  (`WORKFLOW_TRIGGERED_RUNS_MAX_PER_DAY`, default 10, 0 = off), counted under a row lock on the workflow's
  `wf_definitions` row; past it a fire is `deferred` and not retried, like `auto_queue`'s deferred. A version that no
  longer fits is `skipped` with the reason, and the assistant's own cap applies to its triggered runs (`skip_reason`).
  The checks every way of queueing shares moved from the router into `queue_checked_run`.
- **New article** means passing the pipeline's priority gate: fetch stores and scores articles, `auto_queue` runs, then
  `app/workflows/triggers.py` fires each new-article workflow for articles at or above any scoring profile's
  threshold, highest score first (`passed_gate`, sharing the gate's threshold query). It never fails the fetch, and the
  fetch summary counts `workflow_runs`. The worker fires due schedules at the start of every pass.
- **Export** is `workflow_engine/export.py` (so the enterprise gets it) and `cli export-workflows [--dir]` into
  `WORKFLOWS_DIR` (default `../workflows`): the canonical document of each latest version, a manifest of hashes and
  versions, hand edits reported as conflicts (exit 1), a missing folder or bad manifest refused (exit 2). The manifest
  and conflict code is copied from `sync-rules` rather than shared: the engine can't import the app, and the rules
  sync shouldn't depend on the engine. Nothing is removed. (Import came later: "After the slices".)
- **UI.** A Trigger fieldset in the canvas's workflow settings (three choices; for a new article, which integer input
  receives the id, adding `article_id` when there is none; for a schedule, the time and the run input as JSON), the
  trigger sentence on the definition page, and "Queued by new article #N" (linked) or "Queued by the daily schedule"
  on the run page and the runs list. No new screen, so no `ui-designer` consult.
- **After review:** schedule firing never stops the worker (any error is logged; one workflow's failure, or a stored
  document that no longer parses, doesn't stop the others' schedules); a fire checks its key before taking the row
  lock, so passes after today's fire don't lock the workflow; a test fires from several threads at once on both
  databases and fails without the lock; `cli fetch` fetches with triggers off when the registry can't be built; the
  fetch summary counts runs queued before a trigger failure; the coverage evaluation queues through
  `queue_checked_run` (re-runs keep their run's pinned versions by design); `"trigger": {}` is still manual.
- **Deferred:** retrying deferred fires and a trigger per profile.
- **Weekdays and several times a day** (2026-12-09, owner's request; UTC only by the owner's choice). `daily_at` takes
  one time or a list of up to 24, and an optional `days` list (`mon` … `sun`) limits the days; one time and no days is
  stored and fired exactly as before. Several times fire once each (`schedule:<date>T<HH:MM>`), the latest passed only
  after a gap. The canvas has a Times (UTC) field and a box per day with Every day and Weekdays shortcuts; the
  definition page says "Runs on weekdays at 07:00 UTC."; the assistant converts a stated local time to UTC and says
  so. Deferred: a `timezone` field.

## After the slices

- **Nested input checks** (2026-12-10). Run 23 failed at its last step, after spending tokens on the others, because a
  skill declared a list of bare objects and validation compared outer types only. `_misfits` (`validation.py`) now
  compares the two schemas down to the fields of objects in lists, for references and for values written in the
  document, with the rule whole inputs already had: a null that may occur needs an input that takes null. What can't be
  known before the run (free-form objects, several possible shapes, bounds, patterns) is left to it. Every saved
  version in the development database passes; the two runs (22 and 23) that used the faulty skill version are refused
  for that fault. Saving a skill doesn't check the workflows that
  use it, but queuing a run of one does, before anything is spent.

- **Fires that started no run** (2026-12-10). `GET /api/workflows/{slug}/trigger-fires` (`recent_fires` in
  `triggers.py`; `started=false` for the deferred and skipped ones). The workflow page's Runs view lists those above its
  runs, as "Triggered, but not run", with the reason; the Graph view says under the trigger sentence what the live
  trigger last did (a run, or no run and why). They are still never retried.

- **What changed** (2026-12-10). The editors show "Changes from version N" for any edit of a saved definition: open for
  an assistant draft, where it is what a person approves, folded to its line counts for their own edit. The History
  view of workflows, skills, data queries and hunting queries shows what each version changed from the one before it.
  Compared in the browser (`ui/src/workflows/diff.ts`, no dependency): JSON by line, with key order ignored and steps
  and inputs matched by id or name, and long text (instructions, a query) by line under its own name. Moving a step
  reads as a removal and an addition. A draft made from an older version is compared with the latest one, which is
  what saving replaces.

- **Import from files** (2026-12-10). `cli import-workflows [SLUG ...] [--dir] [--save]` over `workflow_engine/importing.py`
  (`plan_import`, `apply_import`). It previews unless given `--save`, because an imported workflow's trigger goes live; a
  refused file stops everything; a file equal to an earlier version here is `behind` and left alone, so an old checkout
  can't undo library edits. A changed file replaces the latest version whoever saved it (the preview names them, and
  earlier versions stay). Checked by loading this repository's folder into an empty database: 19 definitions saved, and
  a second import changed nothing.

- **After review** (of the nested checks, the fires and the diff): `_inline` counted every hop of a schema and cut deep
  ones off, which crashed the new comparison on loops over loops, so it now stops only where a model refers to itself;
  a randomised test holds `_misfits` to what the skills' pydantic models accept, over 1,500 pairs of schemas. The diff
  dropped fields named like ones every object inherits (`constructor`), which a draft could have used to hide an
  input; it now also writes out characters that don't show (`U+202E`), counts a change of line endings, and says which
  step a folded change is in.

- **Archive** (2026-12-10, owner's request). A workflow or skill is archived from its page and restored from its page or
  the library's Archived list (`/library?archived=1`). Two nullable columns on `wf_definitions`; nothing is deleted. An
  archived workflow starts nothing: no run, re-run or trigger, though runs already queued carry on. It can't be saved to
  and its slug stays taken. A skill a workflow in use calls can't be archived; a restored workflow whose skill is still
  archived is refused at Run. The assistant doesn't list archived definitions. The export removes an archived
  definition's file, and an import leaves it archived. Data queries and hunting queries can't be archived yet.

## Building with the assistant

The owner's priority (2026-12-10): a visual workflow builder, with the assistant helping to build workflows and the skills
and tools they need; integrations later. `ui-designer` walked the task "build an idea, including a skill that doesn't
exist yet, try it, fix it, save it" and ranked six increments. The canvas stays the one workplace; the column beside it
switches between **Details**, **Assistant** and, later, **Runs**.

1. **Assistant beside the canvas** (done 2026-12-10, notes below).
2. **Skills beside the canvas** (done 2026-12-10, notes below). A form (instructions, input and output fields, tier,
   limits, tools) with JSON second; create or edit a step's skill without leaving the canvas, saved as its own version.
3. **Try it on the canvas.** Save and run without leaving the editor; each node shows its status and, selected, its
   output or error. Only saved versions run (`wf_runs.workflow_version_id` is required).
4. **Wire new steps automatically** from sources in scope with the same name and a compatible type.
5. **A starting point that asks what you want**: one primary New workflow, opening on "Describe what it should do".
6. **Ask the assistant to fix a failed run**: step statuses and errors only, never step outputs (they can carry article
   text that would steer what it drafts).

Reordered by the owner on 2026-12-11 ([agentic-workbench.md](agentic-workbench.md), "Increments"): 3 is built as that
plan's increment 2 and takes 5 with it; 4 and 6 follow its MVP, and 6's rule also excludes step inputs.

Judged not worth building: a drag palette (slots do it, and by keyboard), connecting by dragging edges (an edge can't carry
a field path, `$input` or `$item`), pan and zoom, multi-select.

### Increment 1 notes

- **Why:** the assistant couldn't see the open workflow, and couldn't read its own earlier draft either (no tool returns a
  draft, and the conversation holds only reply text), so a follow-up made it rebuild the document from memory.
- **API.** `POST /api/assistant/messages` takes an optional `editing`: `document` (JSON text, at most 100,000 characters),
  `selected_step` and `problems`. Text, because a skill's input schema is closed and can't take a free-form object; the
  run then also records exactly what the assistant was shown. The seeded assistant workflow has an optional `editing`
  input and the skill the matching schema and rule. An assistant saved before this answers 409 saying which two files to
  save. **Existing databases:** `PUT` `assistant.skill.json` to `/api/skills/assistant`, then `assistant.workflow.json` to
  `/api/workflows/assistant`.
- **Panel** (`AssistantPanel.tsx`, over `useAssistant.ts` and `AssistantConversation.tsx`, shared with
  `/library/assistant`). Its state lives in `DefinitionEditor`, since the canvas mounts afresh on a view switch; the
  transcript is kept per workflow in session storage (for a new workflow, from its first save). The canvas stays editable
  while a reply is on its way, and a reply is announced without moving focus. An untouched new template isn't sent, so
  the assistant doesn't keep it.
- **Proposed change.** The reply's draft of this workflow, compared with the canvas as it is now (`proposal.ts`: steps added,
  changed, moved, removed, and settings; stored defaults aren't changes). Preview draws it read-only with a word on each
  step; Apply is one `applyCanvas` edit, so Undo takes it back, followed by a Check. If the person edited meanwhile, the
  card says which edits applying would lose and offers to ask again. Anything else it drafts (another workflow, a skill,
  a query, a tool request) is a row as on the assistant's page.
- **The review gate stays.** After an apply, the trigger warning and the open "Changes from version N" show above the canvas,
  as for a draft opened with `?draft=`.
- **Trial** (real model, 2026-12-10, `soc-briefing` with an unsaved edit): asked to add ATT&CK techniques and keep the rest, it
  kept the unsaved text and both steps and added the `article-behaviours` chain (run 26, 24 s, 86,976 tokens); told to
  rename "that new step" to an id already in use, it asked which step was meant (run 27, 9 s, 10,329 tokens).
- **Daily cap** raised from 20 to 60 messages by the owner (2026-12-10), since building by conversation uses them faster. The
  message box says how many are left (`GET /api/assistant/usage`).
- **Open:** two edits to the same step aren't merged.

- **After review** (of Archive and this increment): another workflow's draft is never offered as a change to a new one; a
  preview ends when another message is sent or answered; a correction the step comparison can't name (an unknown field,
  a repeated id) shows as "document structure" and can be applied; whether a proposal is applied follows the undo history
  and survives a save; the summary says what each step runs, not only the id the model chose, and the model's note is
  quoted as its own; a check that comes back after a later edit is ignored. An import no longer fails over an archived
  workflow whose skill is archived too, and a run isn't re-run with a skill archived since.

### Increment 2 notes

- **Where.** "New skill…" heads the Add step chooser (named from the filter's text), "Edit skill" is on a skill or agent
  step, and "Review" is on a skill the assistant drafted. All open `SkillPanel.tsx` in the Details column. Its state is
  in `DefinitionEditor` (`SkillEdit` in `skillEdit.ts`): looking at another step leaves the skill a click away, and
  unsaved skill edits count in the leave question. A skill's own editor shows the same `SkillForm.tsx` as its Form view,
  beside JSON; both edit one document.
- **Fields.** `SchemaEditor.tsx` edits names, types, required, meaning, allowed values and two levels of nested objects;
  deeper levels and lists of lists are shown, and edited as JSON. Bounds and patterns the form has no control for are kept.
- **Taking a value from an earlier step** (`sourceFields`, `asSkillSchema` in `schemaEdit.ts`) adds an input field with
  the source's exact type, every nested field declared (a skill refuses one it doesn't declare, which is what failed run
  23), optional when the source may be null, and wires it when the skill is saved. What a skill can't take (free-form
  objects) isn't offered. A loop's output now carries its sub-steps' outputs in the canvas's schemas too. Checked by
  taking all 17 values `soc-briefing-iocs-enriched` offers after its loop, and validating the result with the engine.
- **Saving** makes the skill's version at once and then one canvas edit: the new step at its slot, or the step it was
  opened from with any new wiring. A skill with tools runs in an agent step and one without in a skill step, so its
  steps change type with it. The panel says which other workflows run the new version from their next run.
- **No validate route for skills:** a refused save saves nothing and returns the same problems, shown by their fields.

## Keeping the handoff current

The enterprise receives this feature by cloning the repository, so the repository must explain itself to an agent that
has never seen this plan's conversation.

- A slice is not done until [enterprise-handoff.md](../enterprise-handoff.md) ("Porting the workflow engine") and
  `api/workflow_engine/PORTING.md` match the code: interfaces, settings, tables, commands, and what is not built.
- A change to any interface in `ports`, to the definition format, or to the `wf_` tables updates both documents in the
  same commit.
- Update the status line at the top of this file when a slice lands.
- Synthetic data only. No enterprise rule, query, hostname or identifier is ever committed here.

## Open facts to settle in the enterprise

None of these blocks work here. Each is answered by looking at the enterprise codebase during the port.

- Whether the backend uses SQLAlchemy and Alembic (decides between the migration and the SQL scripts).
- The catalog's real field names, and whether an entry can hold both a KQL and an XQL query.
- How the assistant registers tools.
- Where a drafted rule should go for review (the `DraftSink` to write).
- How the signed-in user is exposed to backend code.
- Where the runner is hosted, and the restart behaviour that follows.
- Whether the frontend can take `@xyflow/react`.
- Whether the Foundry deployments accept these strict schemas, tool calling with `parallel_tool_calls: false` and
  `reasoning_effort`, and whether reasoning tokens leave room for the answer within `max_output_tokens`. One
  `cli eval-coverage --judge both` against a deployment settles it.
- Whether Foundry should be reached with Entra ID (managed identity) instead of an API key.

## Deferred

- Parallel `for_each`.
- Pausing a run for human approval.
- Schedules in a time zone other than UTC.
- Exporting and importing saved data queries and hunting queries with the library.
- Permissions on definitions.
- Re-expressing the existing pipeline as a workflow and merging profiles with skills.
- Backfilling ATT&CK tags onto this repository's existing rules.
