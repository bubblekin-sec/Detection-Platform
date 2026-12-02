# Plan: Workflow builder

Status: planned on 2026-12-02. No code yet. Slice 1 is next.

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
| 4 | Tools are Python code in the repository. Engineers author only skills and workflows in the UI. No code is written or executed from the UI. |
| 5 | Definitions are stored in SQL as immutable versions and form a shared team library. A deterministic export to files in git comes in slice 9. |
| 6 | Workflows read and propose. No step can approve a rule, write to the rules folder or push anywhere. |
| 7 | Slices 1 to 8 have a manual trigger only. The trigger field exists in the format from the start. |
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
| 18 | A failed `for_each` item does not stop the run. The run ends `succeeded_with_errors`, the item shows `not_assessed`, and the run can be re-run from its failed steps using stored results. |
| 19 | A run is cancellable between steps. |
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
| `CatalogProvider` | `by_technique(ids)`, `search(text)`, `get(id)` returning catalog entries | Synthetic JSON file | The catalog JSON |
| `DraftSink` | Receives a drafted rule with its run and behaviour references | Existing review queue | Wherever the enterprise reviews new rules |
| `Identity` | Returns the current author or run-starter string | Fixed local value | Signed-in user |
| Assistant tool set | Functions with JSON schemas: list tools and skills, get schema, validate a definition, save a draft | Minimal chat panel | Registered in the existing assistant |

`DraftSink` was not discussed in the planning session. It follows from decision 6 and the fact that the enterprise has
its own rule review path; confirm it in slice 4.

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
  "limits": { "max_turns": 1, "max_tokens": 4000 }
}
```

The coverage workflow (illustrative; slice 1 fixes the exact field names):

```json
{
  "kind": "workflow",
  "slug": "article-coverage",
  "trigger": { "type": "manual" },
  "input_schema": { "article_id": "integer" },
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
          "when": "$steps.judge.output.verdict != 'covered'",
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
| `wf_step_results` | Run, step id, item key (for `for_each`), status, output, error, model, tokens |

Run statuses: `queued`, `running`, `succeeded`, `succeeded_with_errors`, `failed`, `cancelled`. A run pins the versions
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
   - One failing judge call yields `not_assessed` for that behaviour and `succeeded_with_errors` for the run.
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
8. **Canvas.** Drag-and-drop editing over the same document. Consult `ui-designer` first.
9. **Triggers and export.** New-article trigger (reusing the priority gate and a daily cap), schedules, and a
   deterministic export of definitions to files, modelled on `sync-rules`.

The original goal (coverage from an article, with suggested rules) is complete at slice 4.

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
- Where a drafted rule should go for review.
- How the signed-in user is exposed to backend code.
- Where the runner is hosted, and the restart behaviour that follows.
- Whether the frontend can take `@xyflow/react`.

## Deferred

- XQL drafting and an XQL schema check.
- Parallel `for_each`.
- Pausing a run for human approval.
- Permissions on definitions.
- Re-expressing the existing pipeline as a workflow and merging profiles with skills.
- Backfilling ATT&CK tags onto this repository's existing rules.
