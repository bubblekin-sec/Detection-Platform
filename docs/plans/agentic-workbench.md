# Plan: Agentic workbench

Status: agreed by the owner on 2026-12-11, who accepted every recommendation in "Decisions" (Q1 to Q8). Increment 1 is
built (2026-12-11; see its notes), and so are increments 2 to 5 (2026-12-11): the MVP is done, with one gap noted under increment 5. Next is "After the MVP". **A session picking this up starts at "Handoff".** The plan reviews
the workflow builder against the owner's workbench target, sets the MVP and orders the work; it replaces the order of
the remaining increments in [workflow-builder.md](workflow-builder.md) "Building with the assistant". Update this line
when an increment lands.

## Handoff

This plan was written in one session and is built in others. Everything a builder needs is in this file, in
[CLAUDE.md](../../CLAUDE.md) (commands, boundaries) and in the code; nothing depends on the planning conversation.

### How to work from it

- Build one increment at a time, in the order of section 8, with the repo's skills: `build-slice` to implement,
  `design-ui` for anything on a screen, `check-portability` when a setting, route or container behaviour changes,
  `review-change` before finishing a change to a contract, stored data or a service boundary.
- Commit and push an increment only after its review findings are fixed. Update the status line above and the
  increment's notes in the same commit.
- A change to an engine interface updates `api/workflow_engine/PORTING.md` and "Porting the workflow engine" in
  [enterprise-handoff.md](../enterprise-handoff.md) in the same commit. Increment 1 adds one (`step_input`).
- The decisions in section 7 are settled. Do not build a pause, a write, a tenant call by an agent, or a run of an
  unsaved document; if an increment seems to need one, stop and ask the owner.
- Nothing before increment 5 needs a real model. Tests use `ScriptedLLM`, `FakeModel` and `FakeHuntingClient`. The
  paid trial in increment 5 is approved for about six assistant messages and two runs, and nothing more.
- `workflows/.platform-manifest.json` and `workflows/workflows/article-techniques.json` are the owner's own
  uncommitted export. Leave them out of every commit.

### The test database is blocked (found 2026-12-11)

`uv run pytest` in `api/` waits for ever on the default test database, `detection_test`. A test run started on
2026-12-06 at 17:18 local never ended: its processes are still alive, one of its connections sits idle in a
transaction, and its `TRUNCATE` waits behind that, holding locks on the `wf_` tables. The database is also still at
migration 0021 of 0025.

- **To see it:** `docker compose exec -T db psql -U detection -d postgres -c "select pid, state, wait_event_type,
  backend_start from pg_stat_activity where datname='detection_test'"`.
- **Way round it, used by earlier sessions:** a second test database, `detection_test2`, exists and is free. Run API
  tests with `TEST_DATABASE_URL=postgresql+psycopg://detection:detection@127.0.0.1:5432/detection_test2`. The test
  session migrates it to head.
- **Real fix, for the owner to approve:** end the stuck run (`uv.exe` and two `python.exe` started 2026-12-06 17:18)
  or terminate its five backends. They belong to another session, so the planning session left them alone.
- The engine's own tests (`uv run pytest workflow_engine/tests`) use `workflow_test` and are not affected.

### Where increment 1 stands

Built on 2026-12-11. What was checked:

- Engine suite: 305 passed on PostgreSQL and SQL Server. API suite against `detection_test2`: 1165 passed, 56 skipped,
  1 xfailed. UI: 312 passed; typecheck and lint clean. The "generated files are stale" test passed with no
  regeneration; no migration.
- The route on a real stored `article-coverage` run (a `when` inside a loop): every skipped `fix` item returned the
  value its condition compared (`check.output.valid` was true), and an item that doesn't exist returned 404.
- The run page rendered in headless Chrome against that run: step rows, a loop's items by their text, each item's
  sub-steps with their inputs, and "Skipped: check.output.valid was true; it runs only when it is false."
- Not checked on a run of `soc-briefing-iocs-enriched`: none is stored, and making one spends model tokens. The loop
  case is covered by the engine tests and `RunSteps.test.tsx`.

**What the route answers** (build increment 2 to this):

```json
{
  "step_id": "words", "item_key": "1", "type": "tool",
  "input": {"text": "BO"},
  "in_loop": true, "item": {"name": "bo"},
  "when": {"reference": "$item.vip", "compared": true, "held": true},
  "error": null
}
```

- `input` is the input as wired. A `for_each`'s is `{"items": <what its reference resolved to>}`. It is null for a
  step its `when` skipped (the runner checks the condition first, so the step received nothing) and when `error` is set.
- `when` is null for a step without a condition. `in_loop` is true for a `for_each` sub-step, whose `item` is given;
  `item_key` is the query parameter that picks it (the item's index, as in the run's `steps`).
- `error` holds a reference that could not be resolved, in the runner's words.
- 404 with one sentence: the run does not exist; the version has no such step; the step did not start in this run (or
  for that item); a sub-step was asked for without its item; an item was asked for on a step outside a loop.
- 409 when the run's stored version no longer reads as a workflow.

**The UI, for increment 2 to reuse beside the canvas:** [RunSteps.tsx](../../ui/src/workflows/RunSteps.tsx) is the step
list for every run page, coverage included. Each row offers Show input, Show tool calls, Show items and Show output as
closed disclosures that render, and fetch, only while open; a skipped step's sentence is fetched with its row. Row keys
are stable, so the 2 s poll never refetches an input, and the panel stays as the person left it when the run finishes. A loop's items are
grouped by stored order (an item's steps follow their loop) and labelled by the item's first text field. The result of
a run whose last step was skipped is the last step that ran, captioned with the skipped one.

**The target** (owner, 2026-12-11). A workbench where a detection engineer arrives with the assistant beside a canvas
and builds a workflow from library components. Six capabilities: a visual canvas, a tool and skill library, an
assistant that writes and changes whole workflows, agentic execution, deterministic execution, and testing and
observability. Six kinds of component: tools, skills, agents, context, logic, controls. One principle above the rest:
the canvas and the assistant change the same structured definition.

**The working MVP** this plan sharpens: from a blank canvas with the assistant beside it, build one of the example
workflows by hand or by asking, run it on synthetic data, see each step's input, output and decision, and have it wait
for a person where one is required.

## How this was checked

- **Names.** Recorded decisions are cited as **WB n** ([workflow-builder.md](workflow-builder.md)) and **AA n**
  ([assistant-authoring.md](assistant-authoring.md)). This plan's own questions for the owner are **Q1** to **Q8**.
- **Marks.** **C**: read in the code at the linked place. **T**: a named test covers it (the test was read or found by
  name; no test was run for this review). **D**: only read in a document. **R**: reported by a reading subagent and not
  checked again.
- **Read whole:** the engine's `definitions`, `runner`, `store`, `validation`, `references`, `registry`, `agent`,
  `triggers`, `ports`, `assistant_tools`, `export`, `importing` and `PORTING.md`; the host's `router`, `__init__`,
  `tools`, `run_proposals` and `hunting/reads`; the UI's `graph.ts`, `canvasEdit.ts` and `proposal.ts`;
  [workflow-builder.md](workflow-builder.md). The rest was read in part or by a subagent whose claims were then checked
  at the lines cited here.
- **Not read whole:** [assistant-authoring.md](assistant-authoring.md) after line 539 (the increment notes). Its
  decisions 1 to 38 were read.
- **Nothing was run for the review.** No worker, no model, no fetch, no test suite. The engine suite was run once
  afterwards, when increment 1 was started (see "Handoff").
- **Reference products** were read from source and documentation on 2026-12-11; see "Reference products: what was read".
  BlinkOps could not be read (its documentation redirects to the app), so nothing here leans on it. CrowdStrike's
  AgentWorks is known only from marketing pages and one developer document.

## 1. Verdict

**The direction is right.** The parts that are expensive to get right exist and are tested: one stored document that
the canvas, the JSON view, the assistant and the import all write through the same validation; typed steps with checked
wiring; an agent as a step with an allow-list, limits and a stored trace; versions pinned per run; re-runs from stored
results; triggers; two databases.

**The MVP needs no change to the definition format, to how the runner executes, or to any `wf_` table.** It needs one
pure engine function (what a step was given), host code (a review item, tool kinds) and presentation. Every engine
change that was considered (approval step, branch step, input column, sub-workflow step, alert trigger, a kind field on
`Tool`) turns out to be needed by none of the three scenarios while WB 6, WB 10, AA 17 and AA 21 stand.

The three things that most need to change:

1. **Where you run, and what a run shows.** You cannot run from the editor (saving leaves it). A step's input is shown
   nowhere, a skipped step does not say why, and the generic run page hides an agent step's tool calls and a loop's
   items although both are stored. This is the widest gap against the MVP sentence, and all of it is a read-only
   function plus screens.
2. **A person's decision as part of a workflow.** Today only a Sigma draft can wait for a person. The plan adds a host
   review item that a workflow's last step files, not a paused run. This is the one place the target and a recorded
   decision pull apart in a way that changes the work; see Q1.
3. **Show the kinds that already exist.** Agents, code tools, the trigger and branches are in the document and the
   engine, but the canvas and the library do not present them as such. This is presentation, plus a kind and an access
   word derived on the host.

Scenario B (false-positive analysis) is blocked by missing host tools and by the synthetic data, which has no recurring
alerts. It is not blocked by the engine, and it comes after the MVP.

**Built beyond this MVP** (stop extending, do not remove): see section 9.

## 2. The owner's list, checked

| Claim | Finding |
| --- | --- |
| Same definition | **Holds on every path.** The editor keeps one `text` state with five writers ([DefinitionEditor.tsx](../../ui/src/workflows/DefinitionEditor.tsx#L269), lines 269, 317, 341, 483, 494, **C**); the canvas is that text parsed. The assistant's preview is separate and read-only, and Apply is one `applyCanvas` (**C**, **T** `AssistantPanel.test.tsx:91`). The skill panel saves the skill as its own version, then places or rewires its step as one canvas edit (**T** `SkillPanel.test.tsx:67`). `?draft=ID` loads into the same text (line 269, **C**). The standalone assistant page writes only `wf_drafts`. Import goes through the same models and validation ([importing.py](../../api/workflow_engine/importing.py), **C**). Exceptions below. |
| Steps | **Holds.** `tool`, `skill`, `agent`, `for_each` ([definitions.py](../../api/workflow_engine/definitions.py#L187), **C**; **T** `test_control_flow.py:39`, `:79`, `:304`). Two additions: a `for_each` cannot carry a `when` (lines 222 to 229), and composition is copying (`article-techniques` repeats `article-behaviours`, **R**). |
| Agents | **Holds.** A skill with `allowed_tools` run by an `agent` step; the library marks it "· agent" (**T** `Library.test.tsx:378`). `Tool` has no category ([registry.py](../../api/workflow_engine/registry.py), **C**). |
| Agents can't reach the platforms | **Holds, and is tested** (`test_platform_reads.py:302`, `test_hunting_queries.py:90`, `test_enrichment_lookups.py:220`). A save that lists such a tool for an agent is refused ([validation.py](../../api/workflow_engine/validation.py#L131), **C**). |
| Approval | **Holds.** No waiting status exists anywhere in the engine (**C**, searched). People act at three places: rule review, every save, and the start of a proposed run. |
| Writes | **Holds.** `draft_sigma_rule` writes a `pending_review` rule and nothing else writes ([drafts.py](../../api/app/workflows/drafts.py), **C**). No GitHub or git code exists (**R**). |
| Triggers | **Holds.** No library workflow uses `new_article`; only `daily-article-stats` uses `schedule` (**R**). Both are tested (`test_workflow_triggers.py:44`, `:115`). |
| Context | **Holds.** The catalog port and saved data queries; nothing generic. |
| Controls | **Holds.** Rules of the platform, not nodes. |
| Observability | **Partly wrong.** Stored, yes. Shown, no: the generic run page lists only top-level steps and reads `trace` only for the coverage judge ([CoverageRunPage.tsx](../../ui/src/workflows/CoverageRunPage.tsx#L894), lines 817 to 821 and 895, **C**). The missing input column does not matter: the input can be derived (section 5). |
| Layout | **Holds, and branches need not change the reasoning.** Drawn as a gate on the step they guard, branches keep the one column. Tracecat does the same (`run_if` on the action, no branch node). The drag palette, edge dragging, pan and zoom stay unbuilt. |

**What either side can write that the other mishandles** (all **C**, [StepInspector.tsx](../../ui/src/workflows/StepInspector.tsx#L738)):

- Editing a `when` list on the canvas re-types its values: a string `"true"` or `"5"` written in JSON becomes a boolean
  or a number (`ValuesText`, lines 738 to 752). The engine compares by JSON type, so the condition changes meaning.
  Fix with increment 4.
- Any canvas edit reformats the whole JSON text.
- The canvas cannot reorder run inputs, draws no edge for `$input`, `$item` or a literal, and draws an unknown step
  type as a Tool ([graph.ts](../../ui/src/workflows/graph.ts)).

### What the list misses

1. **Running costs money.** Skill and agent steps need a worker with a model key. "Run it on synthetic data" is
   synthetic for the tenant and the articles, not for the model. Tests prove the plumbing with scripted models.
2. **Every save is live.** There is no draft or published state and no environment (the mock-up's "Draft v0.3" and
   "Development"). A save of a workflow with a `new_article` or `schedule` trigger arms it. Trying a workflow means
   saving it.
3. **The run page hides what is stored**: a top-level agent step's tool calls and a loop's per-item steps.
4. **A rebuilt scenario A looks poorer than the original.** The coverage views apply only to the slug
   `article-coverage` ([api.ts](../../ui/src/api.ts#L409)); a new slug gets the generic page, without the drafted
   rules' review status.
5. **A workflow has no declared output.** The result is the last step's output, and when the last step is skipped the
   page shows no result ([CoverageRunPage.tsx](../../ui/src/workflows/CoverageRunPage.tsx#L388)). A workflow that ends
   in two branches always skips one.
6. **`not_in` holds for null** ([definitions.py](../../api/workflow_engine/definitions.py#L176)), and a skipped step's
   output is null. An "elevated" branch written `not_in ["low"]` also runs when the agent step was skipped. Branches
   should use `in`.
7. **Code tools cannot be browsed.** The library never lists them ([LibraryPage.tsx](../../ui/src/workflows/LibraryPage.tsx)
   loads no tools); they appear only in the Add step chooser. An agent step's inspector does not show its instructions
   or what each of its tools does.
8. **The synthetic data does not carry scenarios B and C as drawn.** Six alerts from six different detectors, one false
   positive; an alert has no host, account or evidence ([reads.py](../../api/app/hunting/reads.py),
   [defender_alerts.py](../../api/stand_ins/defender_alerts.py)). Nothing reads one alert by id. No hunting query is
   seeded, and they are not exported or imported. Without the Kusto emulator the fake evaluates no KQL
   ([security_api.py](../../api/stand_ins/security_api.py#L26)), so a query filtered by host returns every host's rows.
9. **The assistant cannot use a query it has just drafted.** A workflow draft validates against saved tools only, so
   building scenario C by asking takes a person's save between two exchanges.
10. **Draft-writing tools are open to any agent skill.** `draft_data_query` and `draft_hunting_query` are
    `for_agents=True`, not limited to the assistant. They only write drafts, but an article-steered agent could file them.

## 3. Capability map

### Capabilities

| # | Capability | State | Exists | Missing |
| --- | --- | --- | --- | --- |
| 1 | Visual canvas | Partial | An editable canvas over the one document: add, move, rename, delete, wire, undo ([WorkflowCanvas.tsx](../../ui/src/workflows/WorkflowCanvas.tsx), [canvasEdit.ts](../../ui/src/workflows/canvasEdit.ts), **C**; **T** `Canvas.test.tsx:78`, `:198`, `:221`). One column in execution order; `when` as words and a dashed edge. | No trigger node, no node that reads as a condition or an approval; skill and agent nodes look alike; no run state on the canvas. |
| 2 | Tool and skill library | Partial | Workflows, skills, data queries and hunting queries listed with versions, history and diff (**T** `Library.test.tsx:57`, `:166`). `GET /api/tools` with schemas ([router.py](../../api/app/workflows/router.py#L330), **T** `test_workflows_api.py:212`). | Code tools are not browsable; agents are not a section; no kind, no access word. |
| 3 | Assistant builds whole workflows | Exists | Drafts and edits workflows and skills against the open document; change previewed and applied as one edit ([assistant_tools.py](../../api/workflow_engine/assistant_tools.py), **C**; **T** `test_assistant.py:450`, `AssistantPanel.test.tsx:91`, `:265`). One real-model trial is recorded (**D**, workflow-builder.md "Increment 1 notes"). | A new workflow does not open on the assistant. A drafted query cannot be used in the same exchange. |
| 4 | Agentic execution | Partial | Tool-calling loop with an allow-list, turn and token limits, a stored trace ([agent.py](../../api/workflow_engine/agent.py), **C**; **T** `test_agent.py:142`, `:187`, `:200`, `:247`). Twenty code tools and every saved data query are agent-callable (**C**, counted). | Agents cannot call tenant queries, reads or lookups (by decision). No workflow calls another. |
| 5 | Deterministic execution | Partial | Tool steps, `for_each`, `when`, schedule and new-article triggers ([runner.py](../../api/workflow_engine/runner.py#L248), **C**; **T** `test_control_flow.py:39`, `:79`, `:100`, `test_workflow_triggers.py:115`). | No approval gate in a run; conditions are `in` and `not_in` over one value; no else, no numeric test. |
| 6 | Testing and observability | Partial | Per step: status, output, error, tokens, model, trace, reuse ([store.py](../../api/workflow_engine/store.py#L104), **C**). Run list with filters (**T** `RunsPage.test.tsx:32`). Re-run from failed steps (**T** `test_control_flow.py:118`). Generic run page (**T** `CoverageRunPage.test.tsx:391`). | Step input; why a step was skipped; agent tool calls and loop items on the generic page; running from the editor. |
| – | One definition | Exists | Section 2, first row. | The three canvas exceptions in section 2. |

### Component kinds

| Kind | State | Exists | Missing |
| --- | --- | --- | --- |
| Tools | Exists | Code tools ([tools.py](../../api/app/workflows/tools.py), [drafts.py](../../api/app/workflows/drafts.py), [reads.py](../../api/app/hunting/reads.py), **C**), saved data queries and saved KQL and XQL hunting queries, all served by one registry (**T** `test_workflows_api.py:212`). | A kind and an access word; a page per code tool. |
| Skills | Exists | Instructions, typed input and output, a model tier; written as a form beside the canvas (**T** `SkillPanel.test.tsx:67`). | Nothing for the MVP. |
| Agents | Exists in the engine, not as a library kind | A skill with `allowed_tools`, run by an agent step (**T** `test_agent.py:65`). | A library section; instructions and per-tool descriptions in the inspector. |
| Context | Missing as a kind | The detection catalog (a port), ATT&CK ids, platform datasets through data queries, the tenant's rules through a read. All are tools. | A kind of its own. Not proposed: nothing a scenario needs fails to fit a tool. |
| Logic | Partial | `when` and `for_each` (**T** above). | Else, numeric comparison, two fields in one condition, nested loops, a transform step. |
| Controls | Partial | Validation on save and before queuing, token budgets, turn limits, daily caps, call logs, "what saving approves". Human approval for Sigma drafts only. | An approval a workflow author can place; permissions (WB 21). |

## 4. Scenario walk

### A. Threat intelligence to detection

Built today as the seeded `article-coverage` ([seed](../../api/app/workflows/seed/article-coverage.workflow.json);
**T** `test_workflow_coverage_api.py:105`).

| Target step | What does it today |
| --- | --- |
| Trigger | The `new_article` trigger exists and is tested; the seed is manual. |
| AI agent: extract behaviours | Skill `extract-behaviours`, then tools `verify_quotes` and `check_techniques`. A skill, not an agent. |
| Tool: check coverage | `catalog_candidates`, then `judge-coverage` per behaviour (or the agent `judge-coverage-agent`), then `coverage_report`. |
| Agent + tools: generate and validate | A fixed chain: `draft-sigma-rule`, `validate_sigma`, a repair pass. An agent version needs no code: `validate_sigma` and `convert_to_kql` are agent-callable. |
| Tool + approval: pull request | `draft_sigma_rule` puts a pending rule in Review. A person approves it; `cli sync-rules` writes the files; committing is by hand. |

**First stop:** none in the engine or the tools. Rebuilding it from a blank canvas works today. What stops it matching
the picture is by decision (the pull request, WB 6 and WB 10) and presentational (a new slug gets the generic run
page).

### B. False-positive analysis, scheduled

| Target step | What does it today |
| --- | --- |
| Scheduled tool: retrieve historical alerts | The `schedule` trigger and the `defender_alerts` read as a fixed step (**T** `test_workflow_triggers.py:115`, `test_platform_reads.py`). |
| Deterministic analysis: group recurring patterns | **Missing, and the first stop.** No tool groups a step's output; data queries group only this platform's own datasets. |
| AI agent: analyse benign behaviour | A skill or agent skill, written in the UI. |
| Validation tool: backtest proposed tuning | Missing. Inside the decisions it would evaluate a structured exclusion over rows already retrieved, and the alerts carry too little to test one (no host, account or command line). |
| Human approval: submit recommendation | Missing: nothing but a Sigma draft can wait for a person. |

**First stop:** the grouping tool, and before it the data. The synthetic alerts hold no recurring pattern to group.

### C. Endpoint investigation (the mock-up)

| Target step | What does it today |
| --- | --- |
| Trigger: detection triggered | Missing. A manual run with the alert's fields as inputs works. |
| Tool: collect evidence | A saved Defender hunting query with typed inputs, as a fixed step. None is saved yet; a person saves one first. Needs the emulator for the host filter to mean anything. |
| Agent: investigation agent | An agent skill written in the skill panel, with local read tools. "Query endpoint telemetry" as one of its tools is refused on save (AA 17 and AA 21). |
| Condition: assess findings | Two steps with a `when` over one enum the agent returns. A numeric or two-field test is not expressible. |
| Tool: document findings (low risk) | No tool. A skill step whose output is the run's result serves. |
| Approval: human review (elevated risk) | **Missing, and the first hard stop.** |

**First stop:** the human review. One soft stop before it: with the last step skipped, the run page shows no result.

## 5. Gap classes

### Presentation only (the engine does it; the screens do not show it that way)

- Run from the editor: save without leaving, run, node statuses on the canvas, the selected node's detail.
- Agent tool calls and loop items on the generic run page; a result when the last step was skipped.
- Nodes that read as their kind; the trigger as the first node; a `when` drawn as a gate above the step it guards.
- Agents and code tools as library sections; a page per code tool; the agent step's instructions and tools.
- A Components view in the side column (the Add step chooser, promoted).
- A new workflow that opens blank on the assistant.

### New host code (`api/app/`)

- A route that returns one step's input (it calls the engine function below).
- A review item: a tool `request_review`, a host table, routes to list and decide, a panel on the run page.
- A kind and an access word for each tool, derived from sets the host already keeps (`PLATFORM_READ_TOOLS`,
  `LOOKUP_TOOLS`, the saved-query lists, the assistant's tool set), with a test that fails when a registered tool has
  none. Derived here because the words are this host's; a field on the engine's `Tool` would touch every registration
  and both porting documents to carry them.
- After the MVP, for scenario B: a tool that groups alerts, a tool that evaluates a structured exclusion over retrieved
  rows, and synthetic alerts with a recurring pattern and hand counts.

### Engine

**Proposed: one addition, no format, runner behaviour or table change.**

`step_input`, a pure function that returns what a step was given and what its `when` compared.

- **Why it is possible.** The runner builds a step's input from the pinned version, the run input and earlier outputs
  ([runner.py](../../api/workflow_engine/runner.py#L263), lines 263 to 272) through
  [references.resolve](../../api/workflow_engine/references.py#L45), which is pure. All three are stored and immutable.
  The same holds for a loop item (the list is resolved from earlier top-level outputs), a skipped step (the same
  `resolve` call, line 265), a reused step in a re-run (a step is reused only while nothing before it ran again) and a
  step that is still running.
- **Scenario that cannot exist without it:** all three, as the MVP sentence states them ("see each step's input …
  and decision").
- **Cheaper alternative rejected:** resolving references in the browser from the run and the document. That would be a
  second implementation of the reference rules in TypeScript, free to drift from the runner's.
- **Dearer alternative rejected:** an `input` column on `wf_step_results`. It costs a migration, both SQL scripts,
  copying on reuse and about double the stored size, and buys exactness only if resolution ever stops being a pure
  function of stored data (a clock, a secret). That is the reason to revisit it.
- **Its limit:** the value is the input as wired. A tool's own defaults are applied afterwards and tools are not
  pinned, so the screen says "as wired".
- **Precedent:** n8n stores a node's output and pointers to the nodes that fed it, not its input; Tracecat stores both.

**Considered and not proposed:**

| Change | Scenario that would need it | Used instead | What it would touch |
| --- | --- | --- | --- |
| `approval` step that pauses a run | None while WB 6 and WB 10 stand: in B and C the decision is the last step, and in A the step after it is the pull request those decisions exclude. | A review item filed by the last step (Q1). | Format, validation, runner (wait and resume), statuses, cancel, re-run policy, schema, assistant prompt, about 65 step-type and 30 status sites in the UI (**R**), both porting documents. No table. |
| `branch` step, numeric conditions | None. C's "risk and confidence" fits one enum the agent returns. | `when` with `in`, drawn as a gate. | Format, validation scopes, runner, canvas places, proposal and diff, inspector, assistant prompt. |
| Input column | None. | Derivation, above. | A `wf_` table on two databases. |
| Sub-workflow step | None. The three scenarios are at most six steps in a line. | Copying steps. If it returns, start as a host tool that queues a child run, as Tracecat's `core.workflow.execute` is a registry action and not part of its DSL. | A workflow declares no output; `skill_versions` pins skills only, so pinning a child needs a column; step ids would collide; `run_proposals` reads only a workflow's own steps, so a child could hide a tenant step. |
| Alert or detection trigger | C as drawn. | A manual run with the alert's fields, or a schedule with a `for_each` over `defender_alerts`. | Format and validation, plus a host poller with a watermark that spends the daily tenant quota. Returns when there is a tenant to poll. |
| Kind field on `Tool` | None. | Host derivation, above. | `registry.py`, `ToolInfo`, every registration, both porting documents. |

## 6. The MVP line

**Done means this, and I can try it myself.** With the compose stack, the hunting stand-ins and a worker with a model
key running, I open New workflow and get an empty canvas with the assistant beside it. By hand from the Components
view, or by asking, I build the endpoint investigation: inputs `alert_title` and `device_name`; a saved Defender
hunting query collects that device's process events as a fixed step; an agent skill reads the alert and the rows, may
call local read tools, and answers with a risk (`low` or `elevated`), a confidence and its findings; a write-up step
runs only when the risk is low; a review request runs only when it is elevated. I press Run and give one of the four
synthetic hosts. Each node shows its status on the canvas as the run goes. Selecting a node shows what it was given,
what it returned and, for the agent, each tool call with its input and output; the skipped node says which value its
condition compared. On the elevated path the run finishes and says a decision is waiting; I approve or reject the
finding with a note, and the run page says who decided and when. On the low path the write-up is the result and no
review is asked for. With no worker running, Run says so. With hunting not configured, the collect node fails with that
reason and later nodes never start.

Which path a real model takes on a given host is its judgement; the tests pin both paths with a scripted model.

**In:** scenario C started by hand; scenario A as it already runs; step inputs and decisions; run from the editor;
review items; kinds on the canvas and in the library; the blank start.

**Out, with the reason and what brings it back:**

| Out | Why | Comes back when |
| --- | --- | --- |
| A run that pauses and continues after a decision | No scenario has a step after the decision while workflows only propose. | A step must run after a person's decision in the same run (Q1). |
| Workflows calling workflows | No scenario needs it; it is the dearest engine change considered. | Copied steps have drifted between two saved workflows. |
| Agents querying the tenant | AA 17 and AA 21. | After tenant use, as AA 21 says (Q3). |
| Pull request, any write | WB 6 and WB 10. | An enterprise decision (Q2). |
| Alert trigger | No tenant to poll. | In the enterprise. |
| Branch node, else, numeric tests | `when` over an enum covers the scenarios. | A workflow needs three paths or a threshold its skill cannot return as an enum. |
| Scenario B | Needs two tools and new synthetic data. | Straight after the MVP, as host work. |
| Context as a kind | Everything a scenario reads fits a tool. | A source appears that is not naturally a tool. |
| Draft and published states, environments | One owner; every save is a version. | Real triggers in the enterprise. |
| Permissions, who may decide | No sign-in (WB 21). | The enterprise's identity. The review item records `decided_by` now. |
| Drag palette, edge dragging, pan and zoom, a strip above the canvas | One column still holds; the Components view does the strip's job. | Branches become parallel lanes wider than the column. |

**If two capabilities cannot both fit.** Two do not fit without relaxing a decision: capability 4 in its full sense
(agents that query the tenant, workflows that call workflows) and capability 5's approval as a real pause. Cut the
first outright: agents keep local tools and nothing calls another workflow. Keep the second as a review item rather
than building a thin pause. If one engine change is ever funded, make it the pause, not branches or sub-workflows:
`when` already covers branches, and nothing in the engine covers continuing after a decision.

## 7. Decisions

Made by the project owner on 2026-12-11, accepting each recommendation below.

| # | Decision | Why |
| --- | --- | --- |
| Q1 | A run does not pause. A person's decision is a host review item that a workflow's last step files (`request_review`); the run finishes and its outcome waits. WB 17 stands. | No scenario has a step after the decision while workflows only propose; a pause would change the format, the runner and most of the UI on two databases. It is the first engine change to make afterwards, decided together with WB 6. |
| Q2 | No workflow opens a pull request or writes anywhere. WB 6 and WB 10 stand. | A GitHub token would sit in the process that runs article-steered model steps. The last mile, if wanted, is scripted outside the engine. |
| Q3 | Agents do not query the tenant. AA 17, AA 21 and AA 37 stand. | Text an attacker controls would steer what reaches the tenant and how often. Fixed, reviewed collection steps run first. Revisit after tenant use. |
| Q4 | The MVP's acceptance run is scenario C (endpoint investigation), started by hand, against the fake security API and the Kusto emulator. | It is the mock-up, and it exercises a fixed tenant step, an agent, two branches and a person's decision with one new tool. |
| Q5 | Only saved versions run. Run from the editor saves first; a save that would arm a trigger asks first. | Running an unsaved document needs a table change on two databases. |
| Q6 | The assistant builds no tools. WB 4, AA 1 and AA 8 stand. | No isolation boundary exists for model-written code. |
| Q7 | The assistant starts no runs. AA 33 and AA 34 stand. | Quota is spent on a person's choice, not a model's suggestion. |
| Q8 | A paid trial of building scenario C by asking is approved for increment 5: about six assistant messages and two runs. | Only a real model shows whether it can build it in two exchanges. |

What was weighed for each follows. Q1 to Q3 are where the target and a recorded decision pull apart. Each has four
parts: the target inside the decision, what relaxing it buys and risks, what that costs, and the recommendation the
owner accepted. Q4 to Q8 are smaller.

### Q1. Does a run wait, or does its outcome wait? (WB 17; AA 2)

- **Inside the decision.** The workflow's last step is a fixed tool step, `request_review`, which files a review item:
  a title, the question, and the evidence wired from earlier steps. The run finishes. Its page and the Runs list say a
  decision is waiting; a person approves or rejects with a note; the item records who and when. The canvas draws the
  step as an Approval node. Nothing can run after it in that run.
- **What relaxing buys.** Steps after a decision in the same run: a write behind a gate (the pull request in A, if
  WB 6 also moves), spending behind a gate (a tenant query or twenty lookups only once a person agrees), or a
  gate in the middle of an investigation.
- **What relaxing risks.** Runs that wait for ever, one more per fire of a schedule. Choices that are safety rules and
  must be right on two databases: what Reject does, whether a re-run carries an earlier approval (today a re-run copies
  every succeeded step, so it would, silently), who may decide with no sign-in, cancelling a waiting run. A second
  state machine in the portable engine.
- **Cost of relaxing.** The storage claim was tested and holds: no table or column (statuses are free strings; the
  decision fits the step's output). The work is elsewhere:
  - `definitions.py`: a step type, top level only. `validation.py`: today any step that is not a tool or a loop is
    read as a skill step (lines 201 to 204 and 258 to 259), so an unhandled type would crash, not answer 422.
  - `runner.py`: write the step `waiting` in the same transaction that takes the run out of `running` (otherwise
    `close_open_steps` fails it on the next pass); on resume, skip top-level steps already finished and restore
    `partially_succeeded`.
  - `store.py`: a status; a decide function with a conditional update; `claim_next_run` must keep `started_at`
    (line 412 overwrites it); `request_cancel` must handle `waiting` (today it does nothing and the route answers 200).
  - Host: a decide route, the Runs status groups, the seeded assistant prompt (existing databases need a `PUT`).
  - UI: every place that switches on a step type or a run status.
  - Both porting documents, and tests on both databases.
- **Recommendation: keep WB 17 for the MVP and build the review item.** Take the pause as the first engine
  change afterwards, and decide it together with WB 6, because a write tool should only ever exist behind it.
  The review panel, "who decided" and the Runs filter carry over; the tool stays right for findings that end a run.
- **Precedent.** n8n pauses: its Wait node sets the execution to `waiting`, stores it and resumes it. Tracecat's
  workflow-level interactions are legacy; its gate is an approval on an agent's tool call.

### Q2. A workflow that opens a pull request (WB 6 and WB 10)

- **Inside the decision.** A ends in Review. A person approves; `cli sync-rules` writes `rules/`; a person commits and
  opens the pull request.
- **Relaxing buys** the last mile of scenario A as drawn.
- **Relaxing risks** a GitHub token in the worker, the process that runs article-steered model steps and already holds
  the database and model credentials, and a write whose content a model wrote.
- **Cost.** The pause of Q1, a write tool, a credential, a portability check, and the handoff. The enterprise
  will want its own repository and identity.
- **Recommendation: keep.** If the last mile matters before then, script it outside the engine (`sync-rules`, then a
  person or CI opens the pull request), where no model steers it.

### Q3. An investigation agent that queries telemetry (AA 17, AA 21, AA 37)

- **Inside the decision.** Fixed collection steps run reviewed queries with typed inputs; the agent reasons over the
  rows with local read tools. A second round is already expressible: the agent returns follow-ups, and a `for_each`
  runs `when`-gated fixed queries with them. The mock-up's "Query endpoint telemetry: Read-only" label sits on the
  fixed step.
- **Relaxing buys** pivoting: the agent chooses what to look at next, and how often.
- **Relaxing risks** text an attacker controls (command lines, file names, alert titles) steering which queries reach
  the tenant and how much quota they spend.
- **Cost.** No engine change: an opt-in field on the hunting document and its explanation, `hunting/saved.py` made
  conditional, `run_proposals.py` reading agent skills' tools, a call cap per run and a row cap for agent calls.
- **Recommendation: keep until there is tenant use**, as AA 21 already says. If it moves, make it an opt-in per
  saved query with typed inputs only.

### Smaller questions

| # | Question | Inside the decision | Relaxing buys / risks | Cost | Recommendation |
| --- | --- | --- | --- | --- | --- |
| Q4 | Which scenario is the MVP's acceptance run? | C, started by hand, against the fake API and the Kusto emulator (about a 5 GB image). | A instead runs today with nothing new, and proves less: no review item beyond rules. | C: the emulator profile and one saved query. | **C.** |
| Q5 | Trying a workflow saves a version ("only saved versions run"). | Run saves first; an identical save adds no version; a save that would arm a trigger warns and asks. | Running an unsaved document buys no version growth and no armed trigger; it needs a nullable version and a stored document on `wf_runs`, on two databases. n8n also runs only the stored workflow; Tracecat runs drafts. | A table change. | **Keep.** |
| Q6 | The assistant builds the tools it needs (WB 4; AA 1, AA 8). | Tool requests a developer implements; data and hunting queries as reviewed documents. | Buys speed; risks model-written code in a process with the database and model credentials. | An isolation boundary that does not exist. | **Keep.** |
| Q7 | The assistant runs what it built (AA 33, AA 34). | The person presses Run; the assistant never proposes a tenant workflow. | Buys one click; risks quota spent on a model's suggestion. | Small. | **Keep.** |
| Q8 | A paid trial of "by asking". | Scripted models and fakes until then. | Only a real model shows whether it can build C in two exchanges. Earlier build messages cost 10,000 to 90,000 tokens each. | About six messages and two runs. | **Approve at increment 5**, as earlier trials were. |

## 8. Increments

Each ends in something a person can see. Increments 1, 2 and 4 depend on no decision. Increment 3 depends on
Q1, increment 5 on Q4 and Q8.

### 1. See what a step was given, and everything a run stored (built 2026-12-11)

**Outcome.** On any finished or running run, each step offers its input, a skipped step says what its condition
compared, an agent step lists its tool calls, and a loop lists its items with their steps.

- **Entry point (built):** `GET /api/workflow-runs/{run_id}/steps/{step_id}/input?item_key=`. A separate
  route because the run route is polled every 2 s ([useWorkflowRun.ts](../../ui/src/workflows/useWorkflowRun.ts#L31))
  and already carries every output; inputs repeat upstream outputs, such as an article's text into three steps.
- **Engine (built):** [step_inputs.py](../../api/workflow_engine/step_inputs.py).
  - `resolver` and `wired_input` are the two resolution steps `_run_call` performs, moved here so the runner and the
    reader share one code path. The runner's behaviour did not change.
  - `step_input(definition, run_input, results, step_id, item_key="")` returns a `StepInput`: the input as wired (null
    for a skipped step, which never received one); for a loop, `{"items": …}`; for a sub-step, its item; for a step
    with a `when`, a `Decision` (the reference, the value compared, whether it held); or the error when a reference
    cannot be resolved.
  - It rebuilds the outputs the runner had: top-level steps before this one that have a result row (a skipped step's
    is null) and, for a sub-step, earlier sub-steps with the same `item_key`.
  - It raises `LookupError`, with a sentence a route can show, for a step the version does not have or that did not
    start in the run.
- **Host (built):** the route in [router.py](../../api/app/workflows/router.py), after `get_run`. It
  loads the run's pinned version and `step_results`; 404 for an unknown run, step or item, 409 when the stored version
  no longer reads as a workflow.
- **UI (built):** `RunSteps` moved out of [CoverageRunPage.tsx](../../ui/src/workflows/CoverageRunPage.tsx) into its own
  file ([RunSteps.tsx](../../ui/src/workflows/RunSteps.tsx)), since increment 2 shows the same detail beside the
  canvas. It gained:
  - "Show input" beside "Show output", fetched when opened, labelled "as wired";
  - on a skipped step, a sentence built with `skippedText`
    ([definitions.ts](../../ui/src/workflows/definitions.ts#L172)), such as "Skipped: assess.output.risk was elevated;
    it runs only when it is low";
  - an agent step's tool calls, through the existing `AgentCalls`;
  - a loop's items, each with its sub-steps;
  - as the result, the last top-level step that ran, when the definition's last step was skipped.
- **Tests.**
  - Built and passing: `api/workflow_engine/tests/test_step_inputs.py`, through the real runner with the
    `session_factory` fixture, so on PostgreSQL and SQL Server: a top-level step; a loop and its sub-steps' input and
    item; a skipped step's compared value (`1` is not `true`; a missing field is null); a condition on an earlier
    step's output; a reused step in a re-run; a failed item's step, and the step after it not found; a run stopped
    part way; a loop that failed before its items; an optional input not given; a `$$` literal; an agent step; the
    not-found cases.
  - Built and passing: `api/tests/test_workflows_api.py`: the route's answer for a step that ran and one that was
    skipped, its four 404s and its 409.
  - Built and passing: `ui/src/workflows/RunSteps.test.tsx`: input on request, an input that can't be loaded or worked out, the skipped sentence, tool calls of a top-level agent
    step, loop items, the result of a run whose last step was skipped.
- **Done when:** the outcome above holds on a run of `soc-briefing-iocs-enriched` (a loop) and of `article-coverage`
  (a `when`); the existing runner tests pass unchanged on both databases; the "generated files are stale" test passes
  with no regeneration; there is no migration. `PORTING.md` and the handoff name the function and the route in the
  same commit.

### 2. Try it on the canvas (the old increment 3, with the old 5 folded in)

**Outcome.** I save without leaving the editor, press Run, watch each node's status, and read a selected node's detail
in a Runs view of the side column. A new workflow opens blank, on the assistant.

- Save stays in the editor (today `save()` hands over to the definition page,
  [DefinitionEditor.tsx](../../ui/src/workflows/DefinitionEditor.tsx#L592)). Run sits beside Save: "Run v3", or "Save
  as v4 and run". It reuses `RunPanel` ([DefinitionPage.tsx](../../ui/src/workflows/DefinitionPage.tsx#L670)),
  `useWorkflowRun` and the graph's `marks`.
- To settle in the build: a save that would arm a trigger asks first; results belong to version N and are marked stale
  once the canvas is edited; Run says when no worker is running.
- No engine or API change.
- **Test:** `Canvas.test.tsx`: saves in place, runs, marks each node, shows the selected node's input and output, says
  when no worker is running, asks before a save that arms a trigger.

**Built 2026-12-11**, from a `ui-designer` brief. What was settled in the build:

- "Arms a trigger" means the save switches a trigger on or changes it (`armsTrigger`, `ui/src/workflows/triggers.ts`).
  Keeping the live trigger, or switching it off, doesn't ask. The question is inline under the header
  (`role="alertdialog"`), in `TriggerChange`'s words, and its button repeats the action.
- The run input is checked before anything is saved, so a blank field never makes a version.
- The followed run is in the URL (`?run=ID`, outside the editor's remount key), so a reload keeps it. A first save (a
  new workflow, a draft, `?from=`) moves once to the plain editor URL, replacing the page; that loses the undo history,
  accepted. A run refused after such a save is reported in the notice there, and an edit made while it saved comes
  along unsaved. Run from the JSON view switches to the canvas, where the run input and the run are; an editor opened
  at `?run=` starts on Runs.
- Node words: Running, Done, Done with errors, Failed, Skipped, and Not run once the run has ended; a loop "Done with
  errors · 20 items, 2 failed" (counted from its items when it was cut short); a step inside it "Failed · 2 of 20". Stale results keep the word with "· v3" and lose the tone.
  The step detail is read from the run's own version.
- Cancel is now Close in a workflow's editor. Skills still leave the editor on Save.
- Tests: `ui/src/workflows/RunOnCanvas.test.tsx` (six cases), with the earlier save tests changed to stay in the
  editor. Rendered in headless Chrome on a stored `daily-article-stats` run.

### 3. A person's decision (depends on Q1)

**Outcome.** A workflow whose last step is `request_review` finishes saying a decision is waiting; I decide on the run
page with a note; the run and the Runs list say who decided.

- A new `api/app/workflows/reviews.py`, a host migration (not `wf_`), the tool (`for_agents=False`), routes to list and
  decide, a panel on the run page, a Runs filter.
- **Tests:** one item per run, step and subject across a re-run; a second decision answers 409; an agent skill that
  lists the tool is refused.
- Consult `ui-designer` first: where waiting decisions live is a navigation choice.

**Built 2026-12-11.**

- `review_requests` and `review_request_runs` (migration 0026). The request is keyed on the re-run chain's first run,
  the step and `subject`; every run that asked is linked, and a re-run is linked to its source's requests when it is
  queued (the runner copies a succeeded step without calling its tool), so a run and its re-run both show them.
  `evidence` is one reference (references resolve only as a whole input value, never inside an object), at most
  1,000,000 characters; a NUL or half a surrogate fails the step with the path, and the note loses control characters.
- A run's `decision` summary is `waiting` while any request waits, else its latest decision; the Decision filter uses
  the same rule. Nothing enforces that `request_review` is the last step: the panel shows for any run that asked
  (above the result when a later step made one), and takes the result's place when the result is the request.
- Decisions live on the run page, in the Result's place, with a Decision filter on the Runs list and a count on the
  Runs nav item (the designer's choice: not the Review tab, whose count means Sigma rules). Who decided is the fixed
  `local` until sign-in exists. The editor's Runs view only links to the run page to decide.
- Several requests in one run (a `request_review` inside a for_each, each item with its own subject) show one panel
  each and "N decisions waiting". After a decision the run is read again, so its header says who decided.
- Tests: `api/tests/test_workflow_reviews.py`; `ui/src/workflows/Decision.test.tsx`. Rendered in headless Chrome on a
  real run of a two-step workflow (a re-run of a failed run) against the test database.
- If Q1 goes the other way, this increment becomes the pause, with the work listed under Q1 and these
  defaults to confirm: Reject ends the run in its own status; a re-run asks again unless nothing before the approval
  ran again; approval steps at top level only.

### 4. Kinds, on the canvas and in the library

**Outcome.** A node reads as a Trigger, Tool, Skill, Agent, Loop or Approval; a `when` is a gate above its step; the
side column offers Details, Components, Assistant and Runs; the library lists Agents and Tools, each tool with what it
touches.

- Host: `kind` and `access` on `GET /api/tools`, with the no-drift test. Access words state only what the code
  enforces: whether agents may call it; whether it reads this platform, reads the tenant, calls an outside service or
  writes a draft for review.
- UI: node cards in three tones (plain, model-written, approval), not a hue per kind; the trigger as the first node;
  the gate row; the Components view; library sections and a read-only tool page; the agent step's instructions and
  tools; the `ValuesText` re-typing fix.

**Built 2026-12-11**, from a `ui-designer` brief.

- Host: `api/app/workflows/tool_kinds.py` gives each registered tool a `kind` (`code`, `data_query`,
  `hunting_query`) and an `access` (`computes`, `reads_platform`, `reads_tenant`, `outside_service`, `writes_draft`,
  `asks_person`); data queries read the platform, hunting queries and `PLATFORM_READ_TOOLS` the tenant, `LOOKUP_TOOLS`
  an outside service, and a code tool takes its entry in `CODE_TOOL_ACCESS`, which a test keeps in step with the
  registry. `GET /api/tools` adds `kind`, `access` and `assistant` (one of the library assistant's tools);
  `GET /api/tools/{name}` adds the workflows and agent skills whose latest versions use it (`tool_callers`).
- Canvas: the cards, three tones and the trigger node are in `graph.ts` and `WorkflowGraph.tsx`; a tool step whose
  tool asks a person is an Approval. Choosing the trigger shows the settings with focus on Trigger, and in the Runs view
  what the run was given. A `when` is a pill above its card; the edge's "when" label and the dashed edge are gone.
  The optional approval decision mark was left out.
- Components replaces the add-step chooser as a side view of its own; adding switches back to Details on the new step.
- Inspector: a tool's access sentence and About this tool (a new tab, so the edit stays); a skill or agent step's
  instructions (closed); an agent's tools with their access, a tool the platform doesn't have, and its limits.
- Library: Workflows, Agents, Skills, Tools, Data queries, Hunting queries; tools load on their own, so a failure says
  so and the rest still lists. The tool page is `/library/tools/:name`; a saved query's name redirects to its page.
- `ValuesText` shows values as literals and reads them by the tested field's type; an untyped field keeps a quoted
  value as text.
- Tests: `api/tests/test_tool_kinds.py`; `ui/src/workflows/Canvas.test.tsx`, `Library.test.tsx`, `library.test.ts`.
  Rendered in headless Chrome against the test database.

### 5. Scenario C on synthetic data (depends on Q4 and Q8)

**Outcome.** The MVP paragraph, as an acceptance run.

- An API test builds the workflow and runs both paths with a scripted model and `FakeHuntingClient`.
- A person saves the hunting query once in its editor. It is not seeded, which keeps AA 17 literal.
- The paid trial builds it by asking.
- Optional and last: the two-lane condition group, when two adjacent steps test the same value with disjoint lists.

**API test built 2026-12-11** (`api/tests/test_scenario_c.py`): a saved Defender query `host_processes` with a
`device` input, an agent skill that may call `catalog_candidates`, a write-up skill and `request_review`, run through
the worker with `ScriptedLLM` and `FakeHuntingClient`. Elevated: the write-up is skipped with the compared value, a
decision waits and is approved with a note. Low: the write-up is the result and nothing is asked. No hunting client:
`collect` fails with "Hunting is not configured" and no model is called. Found while building it: a skill takes
closed objects only, so the agent's `rows` schema has to name the columns the query projects; a model building it by
asking needs to know that.

**Accepted 2026-12-11** on the compose stack with the hunting stand-ins (Kusto emulator and fake security API) and
a worker on the Anthropic API:

- The owner saved `find_process_events_for_host` (Defender, a required `host` string, 24 hours, projecting
  `Timestamp`, `DeviceName`, `FileName`, `ProcessCommandLine`) in the hunting query editor.
- **Built by asking in one message** (Q8 expected two): a new workflow opened on the assistant, and one request
  that named the steps, the conditions and the agent's `rows` fields gave `endpoint-investigation` and two skill
  drafts (`assess-endpoint-alert`, strong, may call `catalog_candidates` and `check_techniques`;
  `summarize-endpoint-findings`, fast), which the owner saved. The assistant added the device as the review's
  `subject` unasked. That message cost 190,748 tokens over 10 turns (about 45 s), above the 10,000 to 90,000 of
  earlier build messages: it read the tool list twice and the definition schema twice before saving four drafts.
- **Two runs, both on `ws-fin-07`**, about 10,300 tokens each, all in the agent step. It called `check_techniques`,
  then `catalog_candidates`, and answered `elevated` at 0.93, naming T1003.001 and T1218.011 and the catalog rule
  DET-0011 for the comsvcs.dll MiniDump of LSASS. The write-up was skipped and a decision filed; the owner approved
  run 34 on its run page, which then said who decided and when.
- **Gap:** the low path has not run on a real model; both approved runs took the elevated host. It is pinned by
  `test_scenario_c.py` with a scripted model. A run on `ws-dev-03` (a build script and an echo) is the one to try
  when a real run is next affordable.
- 1 of the 60 assistant messages a day and 2 of the approved runs were used.

### After the MVP

Scenario B (grouping, backtest over retrieved rows, recurring synthetic alerts). The pause, if Q1 calls for it.

### The remaining "Building with the assistant" increments

| Old increment | Fate |
| --- | --- |
| 3. Try it on the canvas | Kept. It becomes increment 2 and gains the input view from increment 1. |
| 4. Wire new steps automatically | Kept, moved after the MVP. Nothing in the MVP sentence depends on it. |
| 5. A starting point that asks what you want | Merged into increment 2 as the default for a new workflow. |
| 6. Ask the assistant to fix a failed run | Kept, moved after the MVP. Its rule (statuses and errors only) now also excludes step inputs, which can carry article text just as outputs can. |

## 9. Built beyond this MVP

Stop extending these; remove none.

- XSIAM: the XQL checks, the client, the reads and the stand-in.
- Hunting query inputs beyond what exists (no new types, no pattern or range checks).
- VirusTotal lookups with their log, caps and cache; no second service.
- The data query interpreter, reader role and editor; no new dataset unless a scenario needs one.
- Export and import with manifests and conflict handling.
- Archive and restore.
- Schedules with weekdays and several times a day; the trigger-fires list.
- The coverage evaluation harness and the judge comparison.
- Tool requests and run proposals.
- The coverage-specific run page: no more generic behaviour added to it (increment 1 moves the generic part out).
- The second model provider.

SQL Server support is not on this list. It is a requirement, and it is what makes every format change expensive.

## Reference products: what was read

Read on 2026-12-11 from the default branches and public documentation. Only what a recommendation above leans on.

| Question | Read | Found | Used for |
| --- | --- | --- | --- |
| Is a branch a node or a property? | Tracecat `tracecat/dsl/schemas.py` (`ActionStatement`); n8n `packages/nodes-base/nodes/If/V2/IfV2.node.ts` and `Switch/V3/SwitchV3.node.ts`; Tines `actions/types/condition.md` | Tracecat: `run_if` on the action, drawn as a badge. n8n and Tines: a node with labelled outputs. | Branches as presentation of `when`. |
| How does a workflow call another? | Tracecat `packages/tracecat-registry/tracecat_registry/core/workflow.py` | A registry action by alias, detached by default; not part of the DSL. | Sub-workflows left out; a host tool first if they return. |
| How does an approval hold work? | n8n `packages/nodes-base/nodes/Wait/Wait.node.ts`, `packages/cli/src/wait-tracker.ts`; Tracecat docs `agents/human-in-the-loop` | n8n: execution status `waiting`, stored and resumed. Tracecat: approvals on an agent's tool call; workflow interactions are legacy. | Q1's precedent, and Q3's shape if it moves. |
| Is a step's input stored? | n8n `packages/workflow/src/interfaces.ts` (`ITaskData`); Tracecat `WorkflowExecutionEventCompact` | n8n: output plus pointers to sources. Tracecat: input and result. | Deriving the input. |
| Does a test run use the saved definition? | n8n `workflows.controller.ts` ("Always load the stored workflow from the database") | n8n: stored only. Tracecat: drafts run from the builder. | Q5. |
| Are agents a library kind? | Tracecat `AgentPreset`; Torq's AI Agent documentation | Both keep agents as saved, reusable things beside workflows. | Agents as a library section over skills with tools. |
| How are tools categorised? | Tracecat `@registry.register` (`display_group`, `namespace`) | Declared at registration. | Considered; derived on the host instead (section 5). |
| Where does layout live? | n8n node `position` in the workflow; Tracecat's canvas positions outside the DSL; Tines Workbench documentation | Tracecat keeps layout out of the definition, as this repository does. Tines puts the assistant in a side panel whose changes are accepted or undone there. | Keeping layout unstored and the assistant in the side column. |

Sources: `https://raw.githubusercontent.com/TracecatHQ/tracecat/main/`, `https://docs.tracecat.com/`,
`https://raw.githubusercontent.com/n8n-io/n8n/master/`, `https://docs.n8n.io/`, `https://www.tines.com/llm/docs/`.
