# Workflow builder review · 12 December 2026

**Recommendation for the next release** — Make it easy to find, assemble and prove a detection playbook. Start with one complete journey from an analyst's question to a decision backed by evidence. Preserve the portable engine, typed steps and person-controlled execution.

Implementation began on 12 December 2026. Keep [the workbench decisions](agentic-workbench.md), [assistant authoring](assistant-authoring.md) and [enterprise handoff](../enterprise-handoff.md) aligned as each change lands.

## Implementation tracker

Each row is independently testable. Check a row after code, regression tests, review and handover notes. Deployment is tracked separately. Findings below describe the original baseline.

| Done | Increment and owner in code | Acceptance check |
| --- | --- | --- |
| Yes | 1A · Review identity in app/workflows/reviews.py and host migration 0027 | A recovered loop item produces a new waiting decision or skips review. Unchanged copies retain the original. Queuing alone links nothing. |
| Next | 1B · Retry creation in workflow_engine/store.py and retry reuse in runner.py | Two concurrent submissions produce one successor. A cancelled unstarted successor costs no additional model call on retry. Exercise both engine databases. |
| | 1C · Editor validation and recovery in DefinitionEditor and WorkflowCanvas | Invalid schedule blocks save and run. Input survives 422. Tools remain available during a skill catalog outage. |
| | 2A · General assistant skill and run proposal tests | Distinguish use, explain and build. Use the evaluation set below. Verify manual-only routing and explicit human start. Version the existing skill separately from its seed. |
| | 2B · Library and Components | Start an inactive template, find tools by outcome and insert a compatible step using keyboard alone. |
| | 3A · SourcePicker, schemaFields and skill editor | Build a quote-checking workflow without JSON. Validate generated schemas and explain missing inputs. |
| | 3B · Graph and inspector | Show branch coverage and skipped paths without changing execution order. Compare representative wide and narrow layouts. |
| | 4A · Host query registry and run dependencies | Queue with v1, publish v2 and prove execution uses v1 unless revoked. Verify exports and reruns. |
| | 4B · Isolated replay harness and Runs panel | Test elevated, low and unavailable evidence with zero outbound calls and zero production writes. |
| | 5A · Playbook packages and promotion | Import each tested package into a clean environment with triggers inactive and dependencies checked. |
| | 5B · Host permissions, operations and transfer | Verify denied access, redaction, recovery and independent handover before production use. |

**1A deployment** — Source implemented, local running stack unchanged. Drain workers and stop old API processes before upgrading the host database to 0027. Deploy API and worker together. Prior associations are preserved as historical records. Verify earlier approvals against their original evidence before relying on them. Downgrade requires the old unique key to remain valid.

## Baseline and confidence

Local HEAD and remote main matched 81774fb. The local API returned assistant skill v9. The latest changes increased the assistant budget and explained loop outputs and schemas. The broader task-routing request still needs implementation. The prior trial recorded two elevated runs on the same host. Low risk and an unavailable connector have scripted coverage in [test_scenario_c.py](../../api/tests/test_scenario_c.py). A scripted response verifies plumbing, not model judgment.

Source review covered the authoring and run surfaces, assistant tools, registry, schemas, validation, execution, persistence, reviews, query resolution, tests and deployment boundaries. The workflow UI suite passed 200 tests across 22 files. Findings below are static unless stated. No browser usability study, concurrency reproduction, backend suite, paid model evaluation or real connector validation was performed in this review.

## What to borrow

| Reference | Documented pattern | Application here |
| --- | --- | --- |
| [Tines testing](https://www.tines.com/stories/docs/stories/testing/) | Saved runs can drive sandbox tests with selected requests mocked. | Turn a redacted run into a regression case. Show exactly which steps used fixtures. Fail closed if any fixture is missing. |
| [BlinkOps variable picker example](https://docs.blinkops.com/docs/integrations/terraform-cloud/actions/files-query) | An earlier step supplies a field to a later action through a picker. | Extend the existing source picker with compatible fields, examples, provenance and missing-value warnings. |
| [CrowdStrike Falcon Fusion SOAR templates](https://developer.crowdstrike.com/foundry/logic-capabilities/workflow-templates/) | Visual templates combine triggers, actions and conditions for on-demand, scheduled and event use. | Package a playbook with sample inputs, required connections, expected outcomes and tests. Let the owner decide when to activate it. |
| [Anvilogic Blueprints](https://www.anvilogic.com/learn/anvilogic-launches-workflow-automation-for-ai-soc) | Natural-language authoring across detection engineering, hunting and investigations. | Enter through a security task. Prefer existing validated workflows. Show the evidence behind each recommendation. |

These are specific design references from vendor material, not hands-on comparisons or claims of feature parity.

## Release blockers for trustworthy playbooks

### 1. A decision needs to identify the evidence reviewed

[reviews.py](../../api/app/workflows/reviews.py#L79) deduplicates by original run, step and subject. [The rerun route](../../api/app/workflows/router.py#L707) carries earlier requests at queue time. [The runner](../../api/workflow_engine/runner.py#L227) executes downstream steps again when earlier work changes. A recovered loop item can change the assessment while the request still shows the earlier approval. An earlier decision can also appear before a new branch is evaluated. This affects the meaning of the displayed decision. Approval currently triggers no response action.

Keep prior decisions as history. Associate the current decision only with a reused step or identical review material. Compare a canonical title, question, subject and evidence snapshot, excluding only explicitly defined volatile metadata. If changed, create a new revision requiring a decision. If skipped, show no active request. Update the unique constraint, summaries, filters and [existing reuse tests](../../api/tests/test_workflow_reviews.py#L129) together. This deliberately revises the current one-request policy and needs agreement.

**Test** — Approve evidence from two of three hosts. Recover the third on rerun. The new run must say Waiting, the original stays Approved, and an identical retry creates no duplicate. Repeat with a changed verdict that skips review.

### 2. Make retries predictable and bounded

- [store.py](../../api/workflow_engine/store.py#L389) checks for an existing successor before inserting. Concurrent requests can both pass that check. Enforce one non-null successor per source in both database dialects and translate the conflict to 409. Test two independent sessions racing. Check for historical duplicates before migration.
- [runner.py](../../api/workflow_engine/runner.py#L220) loads reusable results from the immediate parent. Cancel an unstarted retry and the following retry can repeat a successful paid step. Follow only demonstrably unstarted ancestors, preserving invalidation after any changed work. Verify one model call across the three runs.
- [saved_queries.py](../../api/app/workflows/saved_queries.py#L134) resolves the latest saved query at lookup. A pinned workflow can run a changed query, even across loop iterations. Capture query versions at queue time, retain runtime policy checks and display dependency changes before retry. Test saving v2 after queuing v1. A revoked dependency must fail explicitly. Offer a separate fresh run for latest versions.

### 3. Preserve author intent across interruptions

| Source | User consequence | Correction and regression check |
| --- | --- | --- |
| [WorkflowCanvas field drafts](../../ui/src/workflows/WorkflowCanvas.tsx#L953) | An invalid schedule can remain local while the document retains an older valid value. | Keep invalid edits across panel changes. Block Save and Run and focus the first invalid field. Verify no request after switching panels. |
| [First save and run](../../ui/src/workflows/DefinitionEditor.tsx#L811) | A successful save followed by a rejected start can lose entered test values on navigation. | Carry values and errors in memory across replacement. Reopen Runs and focus the rejected field after a 422. Keep sensitive values out of URLs and browser storage. |
| [Catalog loading](../../ui/src/workflows/WorkflowCanvas.tsx#L85) | A failed skills request can remove usable tools. A missing schema leaves authors guessing. | Load independently, retain successful results and expose Retry beside failures. Verify selection and unsaved edits survive. |

## What an analyst should experience

**“Which techniques in article 23 are missing coverage?”** should find the coverage workflow. **“Which techniques are in article 23?”** should prefer extraction alone. The distinction matters because the [coverage workflow](../../api/app/workflows/seed/article-coverage.workflow.json) can also save pending rule drafts. If a candidate does more than requested, explain the extra effect and offer a narrower path or ask before proposing it.

### General assistant

1. Distinguish doing an investigation, building or editing a workflow, explaining a workflow and inspecting an existing run. Test similar requests with different verbs. Never turn a question about an existing result into a new execution.
2. Start with [list_definitions and get_definition](../../api/workflow_engine/assistant_tools.py#L185). Match the intended outcome, entity, input availability, output and allowed effects. Treat descriptions and event content as data. Inspect the actual steps before making a recommendation. Show the match reason in one sentence.
3. For one clear eligible match, prefill a versioned [run proposal](../../ui/src/workflows/RunProposal.tsx) with input provenance, access, possible draft creation and expected result. A person starts it. With missing data ask only for that field. With two plausible outcomes explain the difference. With no suitable workflow offer a draft.
4. Keep [tenant and lookup restrictions](../../api/app/workflows/run_proposals.py). For “Investigate ws-fin-07”, identify the matching saved workflow and link to its manual page. No proposal card, automatic start or transfer of sensitive input through the URL. For completed runs, link to the actual result. Giving the model access to run evidence requires separate authorization and redaction design.
5. First use the existing catalog. If size warrants it, add filtered summaries with input and output types, effects and examples. Fetch full schemas only for shortlisted components. Track tokens per successful task, turns, repeated tool calls and retries. Compare against v9 on identical scenarios before adding retrieval infrastructure or raising limits again.

**Evaluation set** — Include paraphrases, overlapping workflows, an archived match, an absent article ID, an explicit build request, an explanation request, an unsupported task, a misleading instruction embedded in an article, and restricted matches. Record correct selection, justified clarification, unwanted drafting, blocked proposals and cost. Require zero unauthorized executions or proposals. Use scripted tests for enforcement and a separately approved blind model evaluation for selection quality.

### Canvas design brief

The main job is to turn evidence into a defensible outcome while keeping the current step and its inputs visible. Preserve the existing [node vocabulary and access labels](../../.interface-design/system.md#L73). Keep one editable document shared by canvas and JSON.

| Area | Proposed interaction |
| --- | --- |
| New workflow | Offer Describe a task, Start from a playbook and Blank canvas. Show examples by analyst outcome. A template opens as an inactive manual draft with prerequisites visible. |
| Header | Keep title, version, saved state, Check and Run visible. Separate saving a version from activating scheduled or event execution in a future release. Until then keep trigger confirmation and prominently state what goes live. |
| Insertion point | Clicking + opens the existing Components panel with “Fits this output” above all matches. Search by task, entity and connector as well as name. Explain incompatible choices. Never hide the full catalog. |
| Inspector | Present “Needs”, “Gets value from” and “Produces”. Show a redacted sample, type, required fields and source path. Let the user select a field from an earlier output and preview the mapping. Mark optional, skipped and untyped paths. |
| Graph | Keep execution order distinct from data flow. Highlight only the selected step’s dependencies on demand. Label conditions in plain language. Collapse loops with per-item failures and an example item. Add keyboard actions for insert, reorder and jump to error. |
| Runs | Keep the graph in place. Selecting a failed node shows the given value, expected type, error and suggested correction. Let authors compare two saved versions against one fixture. Distinguish reused, simulated, skipped, failed and live results in text. |
| Review | Rename “Approval” to “Request review” and explain that the run completes. Display run status and decision status separately. Keep the question, evidence changes and reviewer history together. |

**Skill and tool choice** — A tool performs a defined operation, a skill applies one model judgment, an agent chooses among allowed tools within limits, and a loop repeats work. Show those explanations at insertion. For a selected list of behaviours suggest a loop. Inside it suggest a catalog lookup for each behaviour, then a judgment skill. Prefer a fixed step for a known operation. Reserve an agent for decisions about what evidence to consult next.

**Reduce schema work** — Extend [SourcePicker](../../ui/src/workflows/StepInspector.tsx#L506) with “Create skill from these fields”. Generate a closed input schema from selected fields, an editable output contract and a sample check. A nested projection or reshaped list needs an explicit, deterministic mapping operation under the engine's current reference semantics. Never imply that selecting one nested field implicitly rewrites an object. For hunting rows require explicit confirmation of inferred columns and nullability. Warn when a loop consumer expects a different sub-step ID.

**Branching** — [Conditions](../../api/workflow_engine/definitions.py#L161) currently support membership and its inverse. First draw mutually exclusive outcomes as legible paths when equivalence is provable. Warn about gaps and overlaps. A missing verdict must never silently become “clean”. Keep execution sequential. Defer arbitrary graph execution, joins, nested loops and parallelism until ordering, cancellation and budget semantics are specified.

**Usability check** — Give an analyst an article and a blank canvas. Ask them to extract behaviours, verify quotes, check techniques and request review for unresolved evidence without editing JSON. Repeat using keyboard only and a narrow window. Interrupt with a catalog failure and a rejected run. Measure completion, time, wrong mappings and lost inputs. Compare with today's editor before committing to a layout redesign.

## Playbooks to ship with tests

| Analyst outcome | Suggested flow | Cases that must remain distinct |
| --- | --- | --- |
| Detection coverage | Article → quoted behaviours → validated ATT&CK IDs → catalog candidates → assessment → optional pending rule draft | Covered, partial, gap, unsupported quote, unavailable catalog |
| Detection quality | Candidate rule → syntax and conversion checks → telemetry inventory → duplicate comparison → reviewer packet | Invalid rule, missing telemetry, duplicate, ready for human review |
| Alert triage | Approved alert read → normalize host and time → collect bounded evidence → summarize → request review | Elevated, benign with evidence, incomplete, connector unavailable |
| Indicator triage | Extract → filter private or excluded values → fixed lookup → aggregate verdicts → evidence summary | Malicious, clean, unknown, blocked, quota exhausted |
| Hunting handoff | Host and window → saved query → validate returned columns → timeline → analyst questions | No matches, truncated data, schema drift, failed query |
| Shift handover | Scheduled platform counts → unresolved decisions and failed checks → concise briefing with source links | Quiet shift, stale source, backlog, partial report |

These are proposed packages. Some require new adapters or tools. Each should declare its owner, required connections, data leaving the platform, limits, expected output, example case and failure handling. Keep containment, ticket writes and deployments outside the current scope.

**Testing model** — Save a synthetic or explicitly redacted case containing inputs, tool responses, model responses and assertions. Run only saved versions in an isolated harness. Deny network, production credentials, real model calls, draft writes, review creation and trigger activation by default. Substitute recording sinks for intended effects. Assert branch selection, evidence references, call counts and absence of unexpected actions. Missing mocks fail the case. Compare outputs structurally and show changed evidence, paths and costs. Reuse [Scenario C](../../api/tests/test_scenario_c.py) and the existing coverage evaluation corpus first.

## Enterprise transfer and operating model

- **Keep the boundary.** The portable package owns definitions, validation, references, execution and wf_ storage. The host owns identity, authorization, secrets, tool implementations, quotas, review storage and HTTP routes. Preserve [model and catalog ports](../../api/workflow_engine/ports.py) and [package checks](../../api/workflow_engine/tests/test_package.py). Test engine migrations on PostgreSQL and SQL Server. Host PostgreSQL constructs still need equivalents if the host moves to Azure SQL.
- **Separate responsibilities.** Replace [local identity](../../api/app/workflows/__init__.py#L33) with authenticated principals before multi-user use. Enforce read, author, publish, start, review and connector permissions server-side. Test direct API calls and worker execution after permissions change. Record initiating person, executing service, version and decision evidence. Decide separation of duties with the receiving team.
- **Control data movement.** Classify fields allowed in model prompts, external lookups, traces, fixtures and exports. Redact before persistence or transmission. Establish retention and deletion rules. Store connection aliases in playbooks and resolve credentials only in authorized host adapters. Separate synthetic and production configuration.
- **Make promotion reproducible.** Extend workflow export with a dependency manifest for skills, queries, tool contracts, required permissions, test cases and model tiers. Validate on import, map local aliases and preview differences. Keep triggers inactive until explicitly enabled. Rehearse rollback including dependent versions and schedules.
- **Operate the worker separately.** For the proposed Azure Container Apps deployment document UI/nginx, API, migrations and worker as distinct responsibilities. Verify worker liveness, queue age, schedule ownership, cancellation, quota exhaustion and recovery after restarts. Track per-step latency, model usage, redacted failure category and connector throttling. Do not infer production readiness from local Compose.
- **Handover deliverables.** Include an architecture diagram, versioned contracts, dependency inventory, data flow and access matrix, environment configuration without secrets, migration and rollback runbook, synthetic test pack, incident procedures, ownership and unresolved decisions. Require a second engineer to install, import, test, diagnose a failed connector and restore a prior version without help. Update both [PORTING.md](../../api/workflow_engine/PORTING.md) and [the handoff](../enterprise-handoff.md#porting-the-workflow-engine) alongside any engine interface, format or storage change.

## Suggested delivery order

1. **Correctness** — Protect decision history, serialize retries and preserve incomplete edits. Add the regression cases above before widening access.
2. **Discovery** — Teach the assistant task matching and test ambiguous requests. Add outcome-based starters and component recommendations using existing metadata.
3. **Assembly** — Deliver typed mapping, skill generation from selected fields, visible branch outcomes and dependency previews. Use the coverage playbook as the acceptance exercise.
4. **Proof** — Pin query dependencies, ship isolated replay and compare saved versions on elevated, low and unavailable evidence. Add playbook packages only with passing fixtures.
5. **Enterprise pilot** — Complete identity, policy, deployment, monitoring and transfer rehearsals before connecting production tenants. Begin the access and data-flow design in the first increment.

Defer a free-form DAG engine, autonomous tenant access, automatic remediation and a large connector marketplace. The first measure of success is whether a detection engineer can reuse or build a correct workflow, prove both outcomes and explain every decision to a second analyst.
