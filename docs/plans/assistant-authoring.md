# Plan: Developing skills and tools through the library assistant

Status: increments 1 (ask instead of guess), 2 (skill gaps, what a save approves) and 3 (tool requests) built on
2026-12-04; see their notes. Increment 4 (a skill and its workflow in one exchange) was built on 2026-12-08. Increment 5 (the `article_stats` tool and the
daily report workflow) was built on 2026-12-05 and finished on 2026-12-09 with the workflow's first scheduled run
(see its notes). Increment 6 (data query tools the assistant can draft) was planned on
2026-12-06 and built in the order of its sub-increments; 6.1 (the interpreter), 6.2 (the reader role), 6.3 (saved queries as tools), 6.4 (profile fields, `pipeline_runs`
and `detection_rules`), 6.5 (the library's data query pages and editor) and 6.6 (the assistant drafts queries) are
built, see their notes; 6.7 (the paid trial) ran the same day, see its notes. Increment 7 (hunting queries, and
the test data that stands in for Defender XDR and XSIAM) was planned on 2026-12-06 (decisions 19 to 30) and built
in the order of its sub-increments; 7.10 (the paid trial) ran on 2026-12-08, see its notes. Increment 8 (VirusTotal
lookups) was agreed and built on 2026-12-09, see its notes. Increment 9 (runs proposed by the assistant) was built on 2026-12-09, see its notes.

When the library has no skill or tool that fits a request, the assistant develops the missing piece instead of bending
an ill-fitting one. It asks when a request is unclear, and a person reviews everything it proposes before any workflow
can use it. This extends slice 7 of the [workflow builder](workflow-builder.md) and keeps its rule: the assistant never
queues, runs or versions anything.

## Decisions

Made by the project owner on 2026-12-04.

| # | Decision | Why |
| --- | --- | --- |
| 1 | A tool proposal is a spec, never code. The assistant files a tool request; a developer implements it in Python through normal code review. | Tools run in the worker process, which holds the database credentials and the model key, and there is no isolation boundary. A declarative tool that composes existing tools is what a workflow already is; a templated HTTP tool would give the worker its first outbound route and put an interpreter in the portable engine. |
| 2 | Asking is a finished run, not a paused one. A question is a reply whose output has `needs_answer: true`; the answer is the next message, sent with the question in `conversation`. | The run-per-message model already carries the conversation. A paused-run step would add engine statuses and runner logic on both databases for the same visible behaviour (workflow builder decision 17 still holds). The daily cap covers it unchanged; each question spends one message. |
| 3 | Proposals are reviewed by the person who asked for them, from their conversation. No shared proposals list. | Keeps `wf_drafts` unchanged (no status or dismiss columns, no migration). Revisit if a tool request has to reach a developer who was not in the conversation. |
| 4 | Tool requests are stored in `wf_drafts` with `kind = "tool_request"`. | The table already means "proposed, never runnable". `kind` has no check constraint, so this needs no migration. |
| 5 | The assistant may draft workflows with a `new_article` or `schedule` trigger. The editor warns that such a draft runs by itself once saved. | Refusing them in `save_draft` would change the engine tool for every host. |
| 6 | A new skill and the workflow that uses it stay two exchanges. | A workflow draft validates against saved skills only. Increment 4 removes this if it grates. |
| 7 | A paid trial of about five messages follows increment 1 (done; see its notes). | Tests with a scripted model prove the plumbing, not that a real model asks sensibly, and a turn's cost has never been measured. |

Made by the project owner on 2026-12-05.

| # | Decision | Why |
| --- | --- | --- |
| 8 | Model-written code still never runs. Decision 1 stands for anything that needs Python. | Unchanged: article text can steer the model, and the worker holds the database credentials and the model key. |
| 9 | The assistant may draft a declarative tool built from developer-made building blocks, which a person reviews and saves like a skill draft. The first building block is a read-only data query (increment 6). This narrows decision 1's objection to declarative tools: the interpreter lives in this app, not in the portable engine, and a data query adds no outbound route. | Waiting on a developer for every report-style question is too slow for trying things out. A tool request stays the fallback for whatever a building block cannot express. |
| 10 | The first use to prove end to end is a daily report: statistics on the articles sourced in the last 24 hours and the share of high-priority ones that were extracted. A developer builds its tool (increment 5) before any building block exists. | It is the request that first hit the tool gap (2026-12-05), and it exercises the tool request, the schedule trigger and the save warning together. |
| 11 | A second paid trial is approved: about three assistant messages (roughly 100,000 tokens) and one run of the report. | `request_tool` has never been tried with a real model. |

Made by the project owner on 2026-12-06, from the increment 6 planning pass.

| # | Decision | Why |
| --- | --- | --- |
| 12 | A data query over this platform's database is a structured document compiled from an allowlist, never SQL text. | No model writes SQL; article text cannot be named; it validates like a schema. |
| 13 | Saved data queries live in a host table in `app/`, not in the engine's `wf_` tables. | Keeps the engine's definition format and tables unchanged, so porting is unaffected. |
| 14 | Read-only access is a `NOLOGIN` reader role entered with `SET LOCAL ROLE`, not a second login. | No second secret to hold in Key Vault. |
| 15 | No version pinning for data queries (a run uses the latest version and records it); they are callable by agent skills; no preview in the editor yet; `article_stats` stays code; defaults 200 rows and 5 s. | Pinning would change the engine on both databases; the rest are reversible defaults. |
| 16 | Model-written KQL and XQL against Defender XDR and XSIAM (alerts, their status) is wanted, as a second building block after the platform data query (increment 7). | The owner's goal is gathering information from the security platforms, not only this one. |
| 17 | Every hunting query is reviewed and saved by a person before anything runs it; an agent never composes and runs one at run time. | Article text can steer a model; a live query against the tenant must not be shaped by it. |
| 18 | A third paid trial of about three messages is approved, after increment 6.6. | The assistant's choice between a query and a tool request is only shown by a real model. |

Made by the project owner on 2026-12-06, from the increment 7 planning pass.

| # | Decision | Why |
| --- | --- | --- |
| 19 | Defender XDR and XSIAM are both built here against test data we create: hunting tables, alerts with their status, and the platforms' detection rules. Connecting to a real tenant is done in the production environment after porting, not here. | There is no tenant access. The vendored Defender catalog's `AlertInfo` has no status column, so alert status and rules need their own synthetic data rather than a hunting table. This replaces the planner's advice to defer XSIAM. |
| 20 | Saved hunting queries live in a new host table, `hunting_query_versions`, with routes under `/api/hunting-queries`, served by the same registry as saved data queries. | Increment 6's contract stays untouched, and the enterprise will want stricter authorisation on hunting saves. |
| 21 | A saved hunting query is a fixed workflow step only; agents cannot call it. This departs from decision 15 for hunting queries. | An article-steered agent could otherwise choose when and how often the tenant is queried. Revisit after tenant use. |
| 22 | An unknown column is an error in the assistant's draft and a warning in a person's save; an unknown table is an error in both. | The catalog snapshot is two years old; a person may know a newer column. |
| 23 | No inputs at first; then typed scalars rendered as escaped `let` literals ahead of the reviewed body, never spliced into it. Built for Defender XDR in 7.7; XSIAM queries take no inputs (XQL has no `let`). | The hunting API has no parameter binding, and a fixed step's input can be wired from a model step. |
| 24 | The Defender client uses client credentials; managed identity is recorded as the enterprise preference. | Buildable against the fake now; managed identity is a second token function and needs no secret. |
| 25 | The stand-ins are a fake security API in the repo and, opt-in, the Azure Data Explorer Kusto emulator (compose profile, about 2 GB) loaded with synthetic Defender tables, behind that fake. | Without the emulator no layer ever evaluates KQL. Production code keeps one client per platform and no local-only provider. |
| 26 | Every call against a platform is recorded in a host table, `hunting_query_calls`, which also enforces `HUNTING_MAX_CALLS_PER_DAY` (default 50, 0 = off). Hunting is off unless configured. | Audit trail and quota guard. |
| 27 | A fourth paid trial is approved after the assistant can draft hunting queries: about four messages (roughly 160,000 tokens), each saved draft then run on the emulator against a hand count. | Only a real model shows whether its KQL is right. |
| 28 | `cli seed-demo` writes a synthetic platform dataset into the dev database under `demo-` slugs on inactive sources, from builders shared with the tests. | Manual trials of data queries otherwise depend on whatever the real feeds returned. |
| 29 | The rule "all outbound HTTP goes through `app/sources/fetch.py`" gains one exception: the security platform clients in `app/hunting/`, built only by their factory and only by the worker. | The fetcher is GET-only, takes user URLs and refuses private addresses; these clients POST with a token to one host fixed in settings. |
| 30 | What can only be checked with a tenant (API shapes, permissions, quotas, catalog drift, Defender's dialect limits, all of XSIAM) is listed in the handoff, with the query corpus as the first thing to run there. | See decision 19. |
| 31 | The assistant always asks which platform a hunting query is for when neither the message nor the conversation names one; it never infers it from the platforms of saved queries (owner, 2026-12-08). | In the 7.10 trial a request with no platform went to Defender because both saved queries were Defender; what is saved says little about where a new hunt should run. |
| 32 | The assistant calls `save_draft` without a `validate_definition` first, and its skill may take 16 turns and 400,000 tokens a message (the run's budget too; 250,000 from 2026-12-09, raised by the owner on 2026-12-11); `WORKFLOW_MAX_TURNS` defaults to 16 so the seeded skill validates (owner, 2026-12-09). | In increment 4's trial one exchange used all 10 turns and ran past 150,000 tokens; two turns were validations that `save_draft` repeats. On 2026-12-11 three loosely worded build requests each spent 250,000 by turn 12 to 14, mostly guessing how to wire a for_each's output into a skill; 400,000 lets a reply use all 16 turns. |
| 33 | The assistant may propose a run of a saved workflow (`propose_run`, a `run_request` draft) and never starts one: a person starts it with one click on the proposal in the transcript, which goes through the normal run route with the proposed version (owner, 2026-12-09). | Asking for a run in plain words ("a SOC briefing on article 23") without opening the workflow, while text in an article or definition still can't make the assistant spend or query a tenant on its own. |
| 34 | The assistant doesn't offer workflows with a fixed step that calls a saved hunting query or a platform read: those are started from the workflow's page (owner, 2026-12-09). | They use the tenant's quota and send text a person reviewed for runs they choose. |
| 35 | Increment 8 is agreed (owner, 2026-12-09): workflows may look indicators up in VirusTotal. Lookups go through a fixed-origin client built only by its factory for the worker, as decision 29's platform clients do, not through the feed fetcher (owner's choice). | The fetcher can't carry an API key header, would forward one across a redirect, and refuses the local stand-in. |
| 36 | Lookups are developer-built code tools per service (`virustotal_lookup`), never a generic HTTP or templated definition. Only GETs; the answer is summarised, cleaned and marked untrusted. | Decision 1: a saved request template would choose methods and paths (VirusTotal's POSTs submit samples) and return raw JSON to models; the key stays a setting only the worker reads. |
| 37 | Lookups are not `for_agents` and the assistant doesn't propose workflows that use them; every indicator passes `select_indicators`' checks (public, not internal, not reserved) before it is sent. | A person's saved wiring decides what leaves the network and how much quota is spent; text in an article can't steer a model into either. |
| 38 | Lookups have their own log (`lookup_calls`), caps (`VIRUSTOTAL_MAX_CALLS_PER_DAY`, `_PER_MINUTE`, waiting up to 90 s for the minute) and a cache (`LOOKUP_CACHE_HOURS`), apart from the security platforms' calls. | The services' quotas differ, and the cache needs the answer stored. |

Definitions for the report, agreed with decision 10:

- **High priority:** the article's stored score under the latest version of the `detection` profile is at or above
  that version's `priority.threshold`.
- **Extracted:** the article has a pipeline run whose `extraction` stage result is `passed`.
- **Window and breakdown:** articles fetched in the last 24 hours, counted in total and by source.

## Increments

1. **Ask instead of guess.** An unclear request gets a question marked "Needs your answer" and no draft; the answer
   is sent with the question. Prompt, output schema and the assistant page only.
2. **Skill gaps, and showing what a save approves.**
   - The prompt says to reuse when something fits, and otherwise to name what it considered and draft the skill.
   - Opening a skill draft shows what saving approves: the model tier; one call, or an agent with its turn and token
     limits; each allowed tool with its description from `GET /api/tools`; and the schema fields.
   - A workflow draft whose trigger is not manual carries the warning from decision 5.
   - UI and prompt only.
3. **Tool requests.**
   - A new assistant tool, `request_tool`, saves a `tool_request` draft: name, purpose, input and output schemas in
     the skill schema subset, an example, the tools it considered and why they do not fit, what the tool must reach,
     and whether it writes.
   - It refuses a name that is already registered, an invalid schema, and an example that does not match its schema.
   - The transcript row opens a read-only page with the whole spec and Copy JSON.
   - This changes the assistant tool set, a ported interface: update `api/workflow_engine/PORTING.md` ("Assistant
     tools") and the Assistant tool set row in [enterprise-handoff.md](../enterprise-handoff.md) in the same commit.
     The UI code that assumes two draft kinds (`draftHref`, the editor's draft loading) must branch.
4. **Optional: a skill and its workflow in one exchange.** `validate_definition` and `save_draft` accept skill draft
   ids to validate a workflow against; the transcript says to save the skill first.
5. **The `article_stats` tool and the daily report workflow.** Ready to build. Order matters, because the first step
   is the only chance to see a real tool request before the tool exists.
   1. *Trial, before writing the tool.* With the current build and a worker running, send the assistant the report
      request (decision 10, with the definitions above). Expected: a `tool_request` for a tool like `article_stats`,
      no workflow draft, and at most one round of questions. Record what it filed, the tokens and the time in the
      notes. If it drafts a workflow or files nothing, fix the prompt before going on.
   2. *Build the tool* as the developer, using the filed request as the spec where it is sound. It goes in
      `api/app/workflows/tools.py` beside `get_article`: read-only, no model call, no outbound request.
      - Input: `hours` (default 24, bounded) and `profile` (default `detection`). The window ends when the step runs.
      - Output: the window's start and end, the profile version and threshold used, and counts in total and by
        source: fetched, scored, high priority, high priority and extracted, high priority with no finished run yet.
        The tool works out the percentage itself (null when there are no high-priority articles), so no model does
        arithmetic.
      - An article with no score under the latest profile version is counted as unscored, not as low priority.
      - Follow `app/dashboard/metrics.py` for how runs and stage results are counted, and share a query with it
        rather than writing a second definition of "passed".
      - Tests through the tool registry against the test database: an empty window, a mixed window, an unknown
        profile (a `ToolError`).
   3. *Ask again.* Expected: a workflow draft with a `schedule` trigger and an `article_stats` step, optionally
      followed by a skill step that writes the numbers up. Opening the draft shows the "switches it on" warning from
      increment 2. Save it, let the worker fire it, and read the run page.
   - Done when the saved workflow has one succeeded run whose numbers match a hand count of the same window.
   - The request page for the filed request should now say a tool of that name is registered (if the names match).
   - Docs in the same commit: the tool in `CLAUDE.md`, and the trial in this file's notes. No engine change, so
     `PORTING.md` is untouched.
6. **Data query tools the assistant can draft.** Planned on 2026-12-06 (decisions 12 to 18). A data query is a
   structured JSON document: a dataset, an input schema in the skill schema subset, filters, either selected fields or
   grouping with aggregates, an order and a limit. It is compiled with SQLAlchemy from the dataset's allowlisted
   fields, so no model writes SQL and no field outside the allowlist (article text included) can be named.
   1. *Interpreter on `articles`.* `app/workflows/data_queries.py` validates, compiles and runs a query document in a
      read-only transaction with a statement timeout and a row cap (`DATA_QUERY_MAX_ROWS`,
      `DATA_QUERY_TIMEOUT_SECONDS`); `app/workflows/datasets.py` defines the `articles` dataset (no article text).
   2. *Reader role.* A migration creates the `NOLOGIN` role `data_query_reader` with column-level `SELECT` grants and
      grants it to the migrating user; each query runs under `SET LOCAL ROLE`. `check-portability` (Azure: the
      migrate identity needs `CREATEROLE`).
   3. *Saved queries become tools.* A host table `data_query_versions` (immutable versions), routes under
      `/api/data-queries`, and a `ToolRegistry` subclass in `app/workflows/` that serves the latest saved version of
      each query as a tool to both API and worker without a restart. Code tools win a name clash; saving a code
      tool's name is refused. The output records the version. `PORTING.md` and the handoff note that the engine reads
      the registry only through `get` and iteration, and that `wf_drafts.kind` is open to host kinds.
   4. *Profile-relative fields and more datasets.* `scored`, `high_priority`, `extracted` and `finished_run` on
      `articles` (latest version of a named profile), then `pipeline_runs` and `detection_rules`. Checked against
      `article_stats` on the same fixture.
   5. *Editor and "What saving approves"* for a data query draft: the dataset, every field read (untrusted strings
      flagged), "never reads article text", the filters, inputs, output columns, row cap, timeout and read-only role,
      and who can call it. The explanation comes from a validate route, so the UI never re-implements the compiler.
      `design-ui`.
   6. *The assistant drafts queries:* host tools `list_datasets` and `draft_data_query` (a `data_query` draft in
      `wf_drafts`), and a prompt rule: one dataset plus filters, grouping and the listed aggregates is a data query;
      article text, another system, a write or other arithmetic is a tool request.
   7. *Paid trial* (decision 18): about three messages, one a query can answer, one that needs article text, one
      follow-up workflow.
7. **Hunting queries against Defender XDR and XSIAM** (decision 16). Planned on 2026-12-06 (decisions 19 to 30).
   The assistant writes KQL or XQL; a person reviews and saves it as a tool (decision 17), and a workflow's fixed
   step runs it read-only against the security platform's API with a row cap, a lookback and a timeout. Everything
   here runs against test data we create (decision 19); it gives the worker its first outbound route to a non-feed
   host. A saved hunting query is a document: `name`, `description`, `platform`, `query`, `lookback_hours`
   (required, sent as an API parameter), `input_schema`, optional `limit`. The text sent is the reviewed body plus
   `| take N+1`; the output is `{query, version, platform, columns, rows, row_count, truncated, columns_truncated, lookback_hours,
   untrusted: true}`, with rows untyped. No engine change.
   1. *Document, static checks, corpus.* `app/hunting/document.py` and `kql_check.py`: strict parsing; a size cap;
      no dot commands; a denylist of constructs that reach outward or hide what is read (`externaldata`,
      `evaluate`, `cluster(`, `database(`, `search`, `find`, wildcard tables and similar); no call to a
      capitalised function that the query doesn't define, Defender's own apart; then the catalog check in `app/detection/kql_schema.py` (decision 22). A corpus of
      accepted and refused queries under `api/tests/fixtures/hunting/`. No migration, network or settings.
   2. *Saved hunting queries are tools, on a fake client.* `hunting_query_versions`, the routes with `/validate`
      and its explanation, the registry's second source, `for_agents=False`, a disabled client for the API and CLI.
   3. *The Graph client, the fake security API, the factory, the call log and cap* (decisions 24, 26, 29).
      `check-portability`.
   4. *Emulator profile, synthetic Defender tables, expected results for the corpus, and `seed-demo`* (decisions
      25, 28).
   5. *Alerts with status and the platforms' rules, on test data* (decision 19): synthetic Defender and XSIAM
      alerts and detection rules served by the fake API, read through developer-built tools. Its tool shapes get
      their own short planning pass.
   6. *XSIAM:* `platform: "xsiam"`, a small synthetic dataset and field catalog for the XQL check, an XQL client
      against the fake API, and corpus queries with canned results. A wrong XQL query can still pass locally; the
      handoff says so.
   7. *Typed inputs* (decision 23); escaping proven on the emulator.
   8. *Library pages and editor* with "What saving approves": the platform, the exact text sent, tables and columns
      read, lookback, caps, that it runs against the live tenant and uses quota, that every returned string may be
      attacker-written, the callers, and that agents cannot call it. `design-ui`.
   9. *The assistant drafts hunting queries:* a schema tool and `draft_hunting_query` (a `hunting_query` draft in
      `wf_drafts`), and a prompt rule.
   10. *Paid trial* (decision 27).
8. **VirusTotal lookups** (agreed 2026-12-09, decisions 35 to 38). `select_indicators` picks the indicators a lookup
   may send from extraction's output (refanged, public, each once, at most `limit`, the rest listed with the reason);
   `virustotal_lookup` sends one, through a fixed-origin client, recorded in `lookup_calls`, capped per day and per
   minute and cached. A workflow wires them as a fixed `for_each`. The fake security API answers lookups locally.
9. **Runs from the assistant** (decisions 33 and 34). The engine's assistant tool set gains `propose_run`: it checks a
   saved workflow's latest version would run with the given input, as queuing would, asks the host's `run_refusal`,
   and stores a `run_request` draft. The transcript shows each proposal with its input and a Run button. Article ids
   are shown on the article list and page, so a request can name one. Ported interface: PORTING.md and the handoff in
   the same commit.

## Risks to keep in view

- **Injected text shapes a proposal.** A pasted article, or instructions inside a saved definition, can steer what the
  assistant drafts. The gate is the person's save in the editor, which is why increment 2 shows the reviewer the
  prompt, the tools and the limits. Do not give the assistant `get_article`.
- **The assistant's own tools are `for_agents`**, so a proposed skill may list `save_draft`. The increment 2 panel
  must show it.
- **No route is authenticated here.** "Approval" means a route the assistant's tools cannot call. The enterprise must
  put the save routes behind sign-in. A version does not record which draft it came from, so "model-written, approved
  by X" is not auditable yet.
- **Cost.** The ceiling is 400,000 tokens a message (decision 32; 250,000 until 2026-12-11, 150,000 until 2026-12-09) and 60 messages a day (`ASSISTANT_MAX_MESSAGES_PER_DAY`). Every turn re-reads the library, because
  the history the browser sends is reply text only.

## Increment 1 notes

- **The prompt** (`api/app/workflows/seed/assistant.skill.json`) replaces "make a sensible small draft and say what
  you assumed" with ask-first rules. A reply asks or drafts, never both. It asks when an open point would change
  what the draft does, everything in one reply (at most three questions), after looking at the library and before
  writing a document. When nothing in the library fits, it says what is missing and asks how to proceed; increment 2
  replaces that with drafting the skill. It chooses names, slugs, descriptions and limits without asking, takes a
  workflow as run by hand unless the request says otherwise, and after one round of answers drafts and states any
  remaining assumption.
- **The output** gains a required boolean, `needs_answer`, so every reply states whether it is a question. Nothing on
  the server enforces "no draft with a question"; the page shows drafts either way.
- **Existing databases** keep the old skill version until its new document is `PUT` to `/api/skills/assistant`
  (`seed-workflows` never adds a version to an existing definition). A reply from the old version has no
  `needs_answer` and reads as an ordinary reply.
- **UI.** The latest reply, when it is a question, is headed "Needs your answer" and says no draft was saved; the
  label goes once the next message is sent. Focus returns to the message box as for any reply.
- **Tried with a real model** (2026-12-04, `claude-opus-5-5`, four messages, 115,759 tokens in all):

  | Message | Result | Tokens | Time |
  | --- | --- | --- | --- |
  | A clear request for a summarising skill | Drafted it without asking, and listed what it chose | 33,614 | 24 s |
  | "A workflow that enriches the IOCs in an article" | Three questions, no draft, after reading the tools and skills | 26,173 | 28 s |
  | The answer to those questions | Drafted the `extract-iocs` skill and said to save it and ask again for the workflow | 42,676 | 148 s |
  | A workflow that needs a VirusTotal lookup | Said no tool does it, drafted nothing, asked how to proceed | 13,296 | 72 s |

  Four messages show the rules can work, not how often they do. The last row is where increment 3's tool request
  belongs: today the assistant can only ask whether someone can register the tool.

## Increment 2 notes

- **The prompt** now splits "nothing fits" in two. A missing piece a model can do from its input (extract, classify,
  summarise, judge, rewrite) is a skill: the assistant drafts it and says which saved skills it considered. A missing
  piece that needs data or an action no registered tool provides is a tool: it says what the tool would have to take
  and return, drafts nothing that depends on it, and asks how to proceed (increment 3 turns that into a tool
  request). A drafted skill lists tools only when the task cannot be done without them.
- **"What saving approves"** (`ui/src/workflows/DraftApproval.tsx`) sits under the draft banner when a skill draft is
  open in the editor: the model tier and output limit; one model call, or an agent with its turn and token limits;
  each allowed tool with its description from `GET /api/tools`, flagged when it is not registered or not available
  to agents; where the instructions are; and the input and output fields. It reads the editor's current content, so
  it follows edits made before saving. It is shown for drafts only, not for a person's own edit.
- **A workflow draft that changes what starts the workflow** says so, comparing the draft's trigger with the latest
  saved version's (only the latest version's trigger is live): "switches it on" with when it runs, that a schedule
  whose time has passed today runs at once, and its token budget; "changes what starts the workflow"; or "switches
  the workflow off" when a manual draft would replace a scheduled or new-article version. A draft that keeps the
  trigger gets a plain line, and one that is run by hand before and after gets nothing.
- **A skill draft over a saved skill** says that workflows already using it run the new version from their next run.
- `SchemaFields` moved from `DefinitionPage.tsx` to `SchemaList.tsx` so both pages use it.
- **Existing databases** need the new skill document `PUT` to `/api/skills/assistant` again.
- **Not shown in the panel:** which tools write. A drafted skill may list `save_draft`, which appears with its
  description like any other tool; the prompt tells the assistant never to list its own tools.
- **Tried with a real model** (one message, 45,458 tokens, 24 s): asked for a workflow that sorts an article into
  malware, vulnerability or other, it drafted a `classify-article-topic` skill with no tools, named the five saved
  skills it had ruled out, listed its assumptions, and said to save the skill and ask again for the workflow. The
  tool branch was not tried again after the rewording.
- **Not yet shown:** the panel in a browser (tests render it in jsdom).

## Increment 3 notes

- **`request_tool`** (`api/workflow_engine/assistant_tools.py`) is the assistant's seventh tool. It stores a
  `tool_request` row in `wf_drafts` through `store.add_tool_request`: the tool's name in `slug` and `name`, the spec
  in `document` (`purpose`, `input_schema`, `output_schema`, `example`, `considered`, `reaches`, `writes`), the note
  for the person, the author and the run. No migration.
- **It refuses**, naming every problem at once so the model corrects them in one call: a name that is registered,
  a schema outside the skill subset or one that cannot be built, an example that does not match its schema, a
  `considered` entry that names no registered tool, and a request over 20,000 characters. The name must look like a tool name (lower-case words and underscores,
  3 to 63 characters).
- **A request registers nothing.** A workflow that uses the requested name is still refused as an unknown tool, and
  neither library save route accepts a request as a definition; tests hold both.
- **The prompt** files a request when the gap is a tool (asking first when what the tool should do is unclear), saves
  no draft that depends on it, and tells the engineer a developer has to build it. A request may go with a question.
- **UI.** The reply lists a request beside its drafts as "Tool request", with Open request. `/library/tool-requests/:id`
  (`ToolRequestPage.tsx`) shows the spec read-only, says the tool does not exist yet, says so when a tool of that
  name has since been registered (the name matches; nothing else is compared), and says when it could not check.
  Copy JSON copies the spec with its id, author, run, date, note and a line saying a model wrote it, because the
  copy travels without the page. The editor refuses to
  open a request, and the request page refuses a definition draft.
- **Reach.** Per decision 3 a request is reachable from the conversation that filed it and from its URL; there is no
  list of open requests. Handing one to a developer is copying the JSON or the link. Once the conversation is
  cleared or the tab closed, only someone who kept the link can find it, and the assistant cannot see earlier
  requests, so a later conversation may file the same one again. Every tool request has to reach a developer, so
  this is the first thing to revisit: the smallest step is listing a run's requests on its run page.
- **Existing databases** need the new skill document `PUT` to `/api/skills/assistant`.
- **Not yet shown:** `request_tool` with a real model, and the page in a browser.

## Increment 8 notes

- **Built 2026-12-09** (decisions 35 to 38), planned with `change-planner` and reviewed by `change-reviewer` before
  the commit. `app/enrichment/`: `indicators.py` (what may leave the network), `tools.py` (`select_indicators`,
  `virustotal_lookup`), `virustotal.py` (the GET-only client), `factory.py` (worker only), `calls.py` (`lookup_calls`,
  migration 0024: log, caps, cache). The fake security API answers VirusTotal v3 lookups over
  `stand_ins/virustotal_data.py`. No engine change.
- **Review fixes before the commit:** a newline inside a name slipped past the internal-suffix check (a regex `$`
  matches before one): values with spaces, control or invisible characters are refused, and labels and hashes are
  matched whole. Hex or decimal last labels (`10.0.0.0x5`) are refused as addresses. IDNA 2008 with UTS 46 (the
  `idna` package, now declared) instead of Python's IDNA 2003, which turned `faß.de` into another domain.
  `LOOKUP_INTERNAL_DOMAINS` is validated and IDNA-encoded at startup. Only VirusTotal's own `NotFoundError` is "not
  found" (a proxy's 404 would have cached "unknown" for a day). URL fragments are dropped; IPv6 zone ids stripped and
  IPv4-mapped addresses sent as IPv4. The caps count on the database's clock, so workers agree. The assistant's rule
  says to size the for_each to the pick limit and how long lookups hold the worker.
- **Trial** (real model through the local worker, lookups on the fake, article #111, a ClickFix campaign with nine
  hashes): `select_indicators` picked 17 of 22 extracted indicators and left out three file paths and two
  scheme-less URLs (`212.113.98.10/resources/12/y.ps1`), which are now read as http. Run 23 sent all 17 (each a 404 on
  the fake) and then failed at the briefing: its skill declared the lookups as a bare `{"type": "object"}`, which the
  schema subset closes, so every field was "extra". Saving the workflow didn't catch it, since a for_each's output
  isn't checked against the skill's input schema; the skill now lists each field. Run 24 succeeded (49,662 tokens):
  17 lookups from the cache, 2 new, and the briefing gives each indicator its reputation ("not known to VirusTotal",
  "not looked up" for file paths). Run 22, on an article without indicators, looked nothing up.
- **Library:** the `soc-briefing-enriched` skill (v2) and the `soc-briefing-iocs-enriched` workflow (article →
  extract → verify → pick (limit 20) → enrich (for_each of lookups) → briefing), saved through the API and exported;
  the plain `soc-briefing-iocs` is unchanged and still proposable.
- **Open:** everything about the real service (attribute names, error bodies, quota reset, the GUI link) is checked
  only against the fake; see the handoff's "Not built yet". Saving now
  checks a step's output against the next input down to its fields, which refuses the version run 23 failed on (see
  the workflow builder plan, "After the slices").

## Increment 9 notes

- **Built** (2026-12-09, at the owner's request, decisions 33 and 34). Engine: `triggers.check_runnable` is the
  check `queue_checked_run` made before queuing (the input against the workflow's inputs, the version against today's
  skills and tools), now shared; `store.RUN_REQUEST` and `add_run_request` store a proposal (`slug` the workflow,
  `base_version` the version, `document` `{kind, workflow, version, input}`); `assistant_tools.propose_run` takes the
  workflow's slug, its input and a note, refuses an unknown workflow (a draft can't run), an input that doesn't fit,
  a version that no longer fits and the host's `run_refusal`, all at once, and says in its output that a person
  starts it. `AssistantContext.run_refusal` and `register_assistant_tools(run_refusal=)` carry the host's rule; the
  source test that the module never queues still holds. Host: `app/workflows/run_proposals.py` refuses a workflow
  with a fixed step (inside a `for_each` too) calling a platform read or a saved hunting query; agent steps can't
  call either. The drafts API gives a proposal's `latest_version` from the workflow. The seeded assistant skill has
  `propose_run` (12 tools) and a rule: find the workflow and its inputs, one proposal per workflow asked for, ask only
  for a missing required input, say a draft must be saved first, send tenant workflows to their page, and say the
  engineer starts each with Run; it never sees a result. UI: a reply's proposals are listed apart from its drafts,
  each with its version (and a warning when a newer one was saved since), its exact input and Run, which calls
  `POST /api/workflows/{slug}/runs` with the version pinned and becomes "Started: run #N" (kept for the tab in
  session storage, so a reload can't start it twice from the same card); a refused start says why and keeps Run.
  Proposals are not merged by workflow (one workflow on two articles is two). Article ids show as `#N` first in
  the meta line of the article list and page. Tests: the engine (a proposal stored and nothing queued, each refusal,
  the host rule through an agent step), the API through the worker (a proposal, a tenant workflow and a bad input
  refused, nothing queued until the run route is called with the proposal), the refusal inside a `for_each`, and
  the UI (two proposals, Run sending the exact version and input, the started link surviving a reload, a refused
  start). The assistant tests now clear session storage before each test too: a page still mounted when
  `afterEach` ran could write its transcript back. On an existing database, `PUT` the seeded skill to
  `/api/skills/assistant`. Not tried with a real model yet.
  From review (nothing blocking): a bad input hid a stale version (the input is checked first), so `propose_run`
  now also reports `triggers.stale_reasons` when the input is refused; a reply that stopped part way showed its
  proposals as finished ones, so their heading now says it proposed them before it stopped; a card wrote the run it
  started only when the answer came, so leaving mid-request and coming back offered Run again: it now records the
  start as sent first and, coming back to one with no answer, links to the workflow's runs instead of offering Run;
  the platform read names had a second, hand-kept list, now `PLATFORM_READ_TOOLS` beside the registration, with a
  test that every registered read is refused; the source test that the assistant tools never queue also forbids
  `queue_checked_run`, `new_run` and `fire_`; the assistant workflow itself is refused (its reply would never reach
  the transcript); and the article page's `#N` is tested. Not done: two proposals of the same run, made after the
  model corrected itself, are two cards; a refusal names only the first tenant step.
- **9.1, the Runs tab and readable output** (2026-12-09, at the owner's request after trying it: the proposal read
  as a message, and a run's output was hard to read; `ui-designer` with `design-ui`). A Runs tab after Library
  (`/workflow-runs`) lists every workflow's runs but the assistant's own (chosen on their own), newest 50, with
  the workflow's name, the article by number and title, the status in words, filters in the URL, polling while
  any is active and the no-worker banner; `GET /api/workflow-runs` takes no `workflow` for that, a `status` group
  (`active`, `attention`, `finished`) and returns `workflow_name` and `article_title` (one article query per page),
  as does a single run. The run page of another workflow is headed by its name and "On article #N · title", says
  "Run again", shows other inputs as facts, and shows its result only from the definition's last step (read from
  the version the run uses), formatted by shape (`OutputView.tsx`: prose, chips, copyable tables, facts) or as
  wrapping JSON; its steps are named by id and the skill or tool they ran, each output behind "Show output";
  coverage's step words now apply only to `article-coverage` (another workflow's `extract` step was shown as
  "Extract behaviours · 0 found", and a failed run's earlier step was shown as its output). A run opened from the
  list goes back to it. The proposal card says "Proposed run · Not started", shows the article's title, says when no
  worker is running, starts on "Start run", and then follows the run until "Open result →". The assistant's prompt
  says it never claims a workflow ran. Deferred from the brief: a separate run page component, a per-step progress
  bar for other workflows, the Formatted/JSON choice in the URL, the workflow page's runs view reusing the list, and
  paging past 50.
- **9.1.1, review fixes** (2026-12-09, `change-reviewer` on 9.1). The output view shows a timestamp as a date only
  when the whole value is one and a real time (an impossible one, `2026-13-01T…`, threw while rendering and blanked
  the app; `formatDate` now returns a value it can't read unchanged), keeps integers below 10,000 without separators
  (ports, event ids, years), and says when the browser refuses to copy. A running run of another workflow says
  "Running step <id>…", not coverage's progress words; a step called `report` is read as the coverage report only
  when its output has coverage's shape (another workflow's `report` step crashed the page); a last step that is a
  `for_each` with a failed item still shows the result. "Run again" runs the version on the page ("Run v2 again")
  and isn't offered on the assistant's own runs. The Runs list reads at most `limit` rows unless an article filter
  scans the input, each version's name once instead of every run's document; it loads again only after each answer
  (a slow answer was thrown away by the next request, freezing it), clears the rows when the filters change, keeps
  a filter for a workflow it doesn't offer, and shows an assistant run by its message, clipped. A run on an article
  links to "All runs on this article". The proposal card says the article doesn't exist only on a 404 and keeps the
  titles it has loaded for the session.

## Increment 4 notes

- **Built** (2026-12-08, at the owner's request). `validate_definition` and `save_draft` take `skill_drafts`: at most
  five ids of skill drafts made for the same author, one per slug, checked first when a workflow's step names a skill
  (`assistant_tools._skill_drafts`); a skill document refuses the field, and a missing id, a draft of another kind or
  author, or two drafts of one slug is a `skill_drafts:` error, so the model fixes it like any other. A draft wins
  over the saved skill of its slug, so a changed skill and the workflow it fits come together too. The workflow
  draft's output note names each skill draft the workflow uses (found by recording which lookups a draft answered)
  and says to save it first. Nothing is stored about the link: saving the workflow checks it against the saved skills
  as always, so one that needs a new skill is refused until the skill is saved (one drafted against a changed skill
  saves and runs the saved version), and a skill edited before saving can still refuse it. The
  seeded assistant prompt's step 3 says to draft the skill, then the workflow with `skill_drafts`, and to tell the
  engineer to save the skill first (data and hunting queries still take an exchange each, since a workflow names them
  as tools). The UI: a workflow draft whose run also drafted a skill it runs, not saved since, shows "Save its skill
  first" with a link to each skill draft in a new tab (`SaveSkillsFirst` in `DraftBanner.tsx`, the logic in
  `drafts.ts`, which now also holds `draftHref`); if the run's drafts can't be read the notice is left out, since
  saving refuses the workflow anyway. The notice is read when the editor opens, so it stays after the skill is
  saved in the other tab until the page is reloaded. `ScriptedLLM` turns may be functions, for an argument known only
  when the turn comes (a draft's id). Tests: the engine (checked against drafts, a draft over a saved skill, unused
  drafts left out of the note, each refusal), the API through the worker (refused without the skill draft, drafted
  with it, the workflow's `PUT` refused until the skill's is made), and the editor's notice. PORTING.md "Assistant
  tools" and the handoff's assistant row updated. On an existing database the seeded skill is not updated by
  `seed-workflows`: `PUT` it to `/api/skills/assistant`. Not tried with a real model.
  From review: a draft that changes a saved skill does not hold the workflow back (it saves against the saved
  version and runs it), so the note and the editor's notice say "refused" only for a new skill and otherwise that
  the workflow runs the saved version; step 1 of the prompt still said a workflow may use only saved skills; the
  notice links, per skill, only the run's last draft made before the workflow draft (an earlier, superseded draft of
  the same skill is left out); and a stored skill draft that no longer parses is a `skill_drafts:` error, not a
  crash.
- **Real-model trial** (2026-12-09, at the owner's request; `claude-opus-5-5`, the `assistant` skill version 4, API
  and UI rebuilt from d80ecab). One message: "a workflow I run by hand on one article: it reads the article and has
  the model write a short briefing for a SOC analyst: three sentences on what happened, the affected products or
  platforms, and the ATT&CK technique ids the article mentions." Run 12, 43 s, 151,443 tokens, 10 turns, 9 tool calls,
  none refused: it listed the tools and skills, read `extract-behaviours` and ruled it out (it infers ids; this
  should copy the ones written), validated and saved skill draft #5 `soc-briefing` (title and text in; `summary`,
  `affected`, `techniques` with an id pattern out; strong tier; no tools), then validated and saved workflow draft #6
  (`get_article`, then the skill) with `skill_drafts: [5]` both times. The note said a new skill must be saved first,
  and the reply told the engineer to save #5 before #6. It left out `check_techniques` and said why. In headless Edge
  (1400 px) the workflow draft showed "Save its skill first" with a link to skill draft #5 marked as a new skill.
  Saving #6 first was refused (`steps.1.skill: no saved skill 'soc-briefing'`); saving #5, then #6, succeeded. The
  workflow was not run. Finding: the exchange used every one of the skill's 10 turns and ran past its 150,000-token
  step limit (the limit is checked before a turn, so the last turn went over): a request needing one more lookup, or
  one problem to fix, would have failed after both drafts were stored. Two of the turns are `validate_definition`
  calls that `save_draft` repeats, since it refuses an invalid document with the same problems. Changed (decision
  32): the prompt says to call `save_draft` directly and fix what it refuses, and the skill's limits are 16 turns and
  250,000 tokens, with the assistant workflow's budget and `WORKFLOW_MAX_TURNS` raised to match. On an existing
  database, `PUT` the seeded skill to `/api/skills/assistant` and the workflow to `/api/workflows/assistant`.
- **Trial after decision 32** (2026-12-09; skill version 5, workflow version 2). A request of the same shape that
  needed a new skill: "a workflow I run by hand on one article: it reads the article and has the model list the
  indicators of compromise the article names (IP addresses, domains, URLs, file hashes and file paths), each with its
  type and the sentence it appears in." Run 13, 33 s, 151,262 tokens, 10 of 16 turns, 9 tool calls, none refused, and
  no `validate_definition`: it saved skill draft #7 `extract-iocs` (refanged values, the verbatim sentence, five
  types as an enum) and then workflow draft #8 `article-iocs` with `skill_drafts: [7]`, and told the engineer to
  save #7 first. The two turns it no longer spent validating went on reading `article-behaviours`, from which it
  added a `verify_quotes` step on each indicator's sentence, unasked and said so in the reply. So the change bought
  headroom (6 turns and about 99,000 tokens to spare), not a cheaper exchange: the model reads more when it can. The
  drafts were left unsaved.

## Increment 5 notes

- **Trial before the tool** (2026-12-05, `claude-opus-5-5`, run 15, 40,897 tokens, 35 s). Sent the report request
  with the agreed definitions. It filed one tool request (#5, `article_intake_stats`), saved no draft and asked
  nothing. It ruled out `get_article` and `coverage_report` for sound reasons, said "high priority" excludes unscored
  articles, and said it would draft a daily workflow once the tool existed. The spec was sound: input `window_hours`,
  output the window, profile version and threshold, totals and `by_source`, and a share it left out when there were no
  high-priority articles.
- **The tool** is `article_stats` in `api/app/workflows/tools.py`, named as in this plan rather than as filed, so the
  request page does not report request #5 as registered. Taken from the request: the window bounds, the version and
  threshold, the by-source breakdown and a null ratio when there are no high-priority articles. Added from the plan:
  the `profile` input, `scored`, `unscored`, `high_priority_not_run` (no run of the profile that ended after at
  least one stage: none, only queued or running ones, or one cancelled before a worker took it), and `extracted_percent` (one decimal) in place of a 0-to-1 share. `hours` runs from 1 to 720, and the window ends at the database's clock, which stamps `fetched_at`. Runs
  and "a stage passed" come from `app/dashboard/metrics.py` (`profile_runs`, `passed_stage`), which the funnel's
  relevance count now uses too; a pass in any run of any version of the profile counts. An unknown profile, or one
  with no priority threshold, is a `ToolError`. Tests: `api/tests/test_article_stats.py`.
- **Asked again** (run 16, 88,949 tokens, 30 s), with the first exchange as conversation and "every day at
  07:00 UTC". It drafted `daily-article-stats` (draft #6): a `schedule` trigger at 07:00 passing `hours: 24` and
  `profile: detection`, both required inputs, and one `article_stats` step with no write-up skill. It pointed out the
  tool's differences from its request (a percentage, extra counts). It kept a `token_budget` of 100,000 that a run
  with no model step never uses.
- **Hand count.** On the live database, a separate SQL query over the last 24 hours and the tool called in the API
  container agreed: 150 fetched, 150 scored, 10 high priority, 9 extracted, 0 with no finished run (90.0%).
- **Not done yet:** saving draft #6 in the editor (a person's step: opening it there should show the "switches it on"
  warning, and since 07:00 has passed it runs on the worker's next pass), then reading its first run and comparing
  it with the hand count for the same window. The request page and the warning have not been checked in a browser.
- **Done** (2026-12-09). The development database had been reset, so draft #6 was gone and the newest real article was
  a week old. The workflow was recreated by hand from the document above (`daily-article-stats`: the `schedule`
  trigger at 07:00 UTC passing `hours: 24` and `profile: detection`, one `article_stats` step, a `token_budget` of
  100,000) and saved through `PUT /api/workflows/daily-article-stats` at the owner's word, after `cli seed-demo` put
  synthetic articles in the window. One worker pass with `LLM_PROVIDER=offline` (so nothing could spend) fired the
  schedule (`wf_trigger_fires` key `schedule:2026-12-09`) and ran it: run 11 succeeded, started by `trigger`, 0
  tokens. Its output (profile version 2, threshold 37.5): 8 fetched, 7 scored, 1 unscored, 5 high priority, 1
  extracted, 3 with no finished run, 20.0%; Demo Alpha 4/4/0/4/1/2 (25.0%), Demo Beta 4/3/1/1/0/1 (0.0%). A separate
  SQL count over the run's exact window, written without the app's metrics code, gave the same numbers per source
  and in total, as does `tests/test_demo.py`'s hand count. A second pass fired nothing (once a day). Still unchecked:
  the editor's "switches it on" warning in a real browser (it is covered in jsdom), since no draft was opened.

## Increment 6 notes

- **6.1, the interpreter** (2026-12-06). `validate_data_query` and `run_data_query` in
  `api/app/workflows/data_queries.py`; the `articles` dataset in `datasets.py`. Choices the plan left open: inputs
  are a JSON Schema in the skill subset and a filter may reference only a required input (`$input.<name>`); the
  document is parsed strictly, so what a person reviews is exactly what runs; a date-time without an offset is UTC;
  `truncated` means the platform cap cut the result, never the query's own `limit`; `read_only` refuses a session
  that already has an open transaction, because PostgreSQL lets a transaction turn read-only after it has written.
  Tests: `api/tests/test_data_queries.py`.
- **6.2, the reader role** (2026-12-06). Migration 0018 creates `data_query_reader` if missing (roles are
  cluster-wide; a downgrade revokes the grants and keeps the role), grants it `USAGE` on the tables' schema and
  `SELECT` on the `articles` and `sources` columns the dataset names, and makes the migrating user a member.
  `read_only` switches to it with `set_config('role', ...)`, the bound form of `SET LOCAL ROLE`; a missing or
  ungranted role is a `ToolError`, never a fallback to the app's own role. `USAGE` is granted on the schema
  `articles` lives in: a fresh PostgreSQL 17 leaves it to PUBLIC, but the long-lived compose volume did not.
  A test selects every field of every dataset as the role, so a field added without its grant fails.
  Portability: the migrate user needs `CREATEROLE` on Azure Database for PostgreSQL, and a deployment whose api or
  worker connect as another user must grant the role to that user (handoff, `DATABASE_URL` row).
  Checked (2026-12-06) on a scratch PostgreSQL 17 as a `CREATEROLE` user that is not a superuser, as on Azure: the
  migration ran on two databases (the second only notices the existing grant); creating the role gave that user
  ADMIN without SET, and the migration's own grant added SET, so its queries ran as the role and were refused
  `content_text`; another login with table access but no grant got the `ToolError`. Not checked on Azure itself.
- **6.3, saved queries become tools** (2026-12-06). `data_query_versions` (migration 0019) holds immutable versions;
  `PUT /api/data-queries/{name}` validates and saves (200 and nothing saved when identical, 422 for every problem or
  a built-in tool's name, 409 on a concurrent save), with `GET` for the list, the latest, the versions and one
  version. `SavedQueryRegistry` (`app/workflows/saved_queries.py`) is what `build_registry` returns: code tools
  first, then each saved query's latest version, read from the database on every lookup and built once per version.
  A query's tool is `for_agents`, takes its input schema, and returns `{query, version, rows, row_count, truncated}`
  with the rows typed column by column (nullable only where the column or aggregate can be null), so a workflow's
  reference to a column the query doesn't return is refused on save. A saved version that no longer validates
  (a dataset changed) is left out with a warning in the log. Aggregate names that would shadow a pydantic attribute
  (`json`, `model_*`) are refused. Left for 6.5: the validate route and a `data_query_version` on `GET /api/tools`.
  The engine's code is unchanged; PORTING.md now states that it reads the registry only through `get` and
  iteration, with engine tests on both databases for a tool step, an agent step and the assistant's `list_tools`.
  From review: versions are listed newest first, as the library's are; a built-in tool that later takes a saved
  query's name wins, is logged, and the query's routes say `hidden_by_built_in_tool` (no delete route yet); a saved
  version that can't be built is left out of the tool list rather than failing it; an input schema that can't
  become a model is refused on save. Deferred: the note that `wf_drafts.kind` is open to host kinds goes into
  PORTING.md and the handoff with 6.6, when the first host kind is written. Watch: validation now takes a second
  pooled connection per request for the registry's lookup (fine at this load; memoise the saved list per
  validation if it grows). Follow-up: `export-workflows` does not export data queries, so a library rebuilt from
  `workflows/` would name unknown tools.
- **6.4, profile fields and more datasets** (2026-12-06). A query document gains an optional `profile` (a slug):
  required when it uses a field marked `profile`, refused when it uses none, so the reviewed document says which
  profile its numbers are relative to. On `articles`: `priority_score` and `high_priority` (null when unscored:
  neither high nor low), `scored`, `extracted` and `finished_run`. The threshold question from the 6.2 review is
  settled without a view: `run_data_query` looks up the latest version and threshold as the app's own role, in a
  transaction it then rolls back, and binds them into the query; the reader is never granted a profile definition.
  The result (and a saved query's output model) gains `profile: {slug, version, priority_threshold}`. `extracted`
  and `finished_run` reuse `passed_stage` and the new `finished_runs` in `app/dashboard/metrics.py`, which
  `article_stats` now uses too. A new aggregate, `count_true` (boolean fields), lets one query count several flags.
  `pipeline_runs`: profile, version, status, trigger, times, each stage's status, and token totals; no errors,
  outputs or prompts. `detection_rules`: origin, title and level (both `untrusted`: model-written from the
  article), status, review time, duplicate flag; no Sigma, rationale or notes. Migration 0020 grants the columns.
  Checked against `article_stats` on its mixed-window fixture (`tests/test_article_stats.py`): two queries, all
  articles and the high-priority ones by source, give its per-source numbers. `article_stats` stays code (decision
  15): its "not run" is a difference of two counts, which a query can't compute.
  From review: saving a query that names a profile that doesn't exist is refused (it would fail on every run), and
  a test proves the reader role can't read the columns no dataset offers (profile definitions, stage outputs and
  prompts, run errors, rule bodies, rationales, reviewer notes and behaviours), so a table-wide grant can't slip in.
- **6.5, data queries in the library** (2026-12-06), from a `ui-designer` brief. `POST
  /api/data-queries/{name}/validate` runs every save check (`check_data_query`, which `save_data_query` now calls)
  and returns an explanation written by `app/workflows/query_explain.py`: the dataset, each field read (untrusted,
  profile-relative, returned or only filtered on), the filters in words, inputs, the row shape and columns, order,
  limit, row cap, timeout, role, the profile version and threshold it would read, the latest version, and its callers
  (`tool_callers` in `router.py`: workflows whose latest version has a tool step naming it, skills listing it).
  `GET /api/tools` gains `data_query_version` (the 6.3 leftover); the skill approval panel says when an allowed
  tool is a saved query and links to it. UI: a third library table, `DataQueryPage` (Overview from the validate
  route, JSON, History; a query hidden by a built-in tool says so and offers no Edit) and `DataQueryEditor` (JSON
  beside "What saving approves", checked 400 ms after typing stops; an answer is shown only for the text it was
  for; live problems don't move focus, a refused save does; 409 keeps the edit). The problem list is not shared
  with `DefinitionEditor`: that one is keyed to workflow steps. Deferred: a "Try it" run (decision 15 says no
  preview yet), and opening `data_query` drafts with `?draft=` (6.6).
  From review: the row limit's sentence is written by the server and says a query's own limit never sets
  `truncated`; an untrusted field only counted (`count`, `count_distinct`) is not "returned", while `min`/`max` of
  it is; grouped order words follow the result column's type; live problems sit in the explanation column so the
  JSON never moves while typing (a refused save still puts them above it and moves focus); an intervening save is
  reported; the explanation lists fields through the compiler's own `fields_used`, and the threshold through
  `priority_threshold`. Left: `GET /api/tools` reads the saved queries twice (a save between the reads can pair a
  schema with the next version number; cosmetic); no UI test pins a late answer, Try again or the leave guard; no
  browser check was run.
- **6.6, the assistant drafts queries** (2026-12-06). Host tools in `app/workflows/query_drafts.py`, registered by
  `build_registry` for agents: `list_datasets` (each dataset's fields, typed and described, with `untrusted` and
  `profile` flags; the filter ops, aggregates and document format) and `draft_data_query` (checks as saving would,
  `check_data_query`, refusing with every problem; stores a `data_query` row in `wf_drafts` with the latest saved
  version as `base_version`). The seeded `assistant` skill lists both, and its instructions add the rule: counts,
  lists or totals from one dataset with filters, grouping and the listed aggregates are a data query; article text,
  another system, a write or other arithmetic is a tool request; a workflow that needs a new query takes two
  exchanges, as one that needs a new skill does. `GET /api/drafts` reports a query draft's latest saved version.
  UI: the transcript lists it as "Data query" and opens `/library/new/data-query?draft=ID` (or the edit route once
  saved; a new-query draft saved since redirects there); `DraftBanner` is shared with `DefinitionEditor`. PORTING.md
  and the handoff now say `wf_drafts.kind` is open to host kinds (the 6.3 deferral). Existing databases need the
  skill `PUT` to `/api/skills/assistant` (seeding never adds a version). Scripted-model tests only; the real model's
  choice between a query and a tool request is 6.7's question.
  From review: the prompt's example of a query is a count, never a share (a percentage is arithmetic, and
  `article_stats` already gives the daily report's); `list_datasets` also returns the saved queries' documents, so
  an edit starts from the saved one, and a draft under a saved name says in its result that it replaces that
  version; the ask-or-draft rule names `draft_data_query`; the format text says aggregates need no `group_by`;
  `register_query_draft_tools` takes the engine's `author_of_run` hook. For 6.7, watch whether the decision-10
  request goes to `article_stats` or a counts-only query.
- **6.7, the paid trial** (2026-12-06, decision 18). Real model through the compose stack (rebuilt from 8273dbb; the
  `assistant` skill `PUT` as version 6). Four messages, 158,507 tokens in all, each 12 to 21 s:

  | # | Message | Outcome | Tokens |
  | --- | --- | --- | --- |
  | 1 | Per source, articles fetched in 24 h, high priority, and extracted (the decision-10 report) | No draft: it found the saved `daily-article-stats` workflow (`article_stats`, 07:00 UTC) and offered changes. Right: reuse over a duplicate query. | 62,893 |
  | 2 | Rule review backlog per source and status, rules drafted in 7 days | `data_query` draft `rule_review_backlog_by_source`, valid first time (`group_by` source and status, `count`); the reply says why statuses are rows, not columns, and what it chose. Saved by the owner in the editor. | 22,774 |
  | 3 | Articles mentioning "ransomware" in their text this week, per source | `tool_request` `article_text_term_counts`: says why neither a query nor `article_stats` can, assumptions stated, nothing drafted on it. Its description gives `hours` a default of 168 that its schema doesn't carry. | 36,720 |
  | 4 | A weekday 08:00 UTC workflow running that query and summarising it "for the team" | Asked two questions, no draft: schedules are daily (no weekdays), and nothing posts messages, so is a run's output enough or is a posting tool needed. It found the saved query listed as a tool and said a summary skill comes first. | 36,120 |

  Every message took the right path: reuse, query, tool request, question. Stopped after four, before the
  follow-up's skill and workflow drafts (two more exchanges and a save), to stay within "about three".
  Not shown: a workflow drafted around a saved query by a real model (the engine path is tested with fakes).
  Product gaps it surfaced: weekday schedules, and a tool to post a run's output.
  From review: `min` and `max` are refused on boolean fields (PostgreSQL has neither; `count_true` instead); an
  aggregate named like a profile field and ordered by is not a use of that field; and a save is compared with the
  stored document as parsed, so a 6.3 document without `profile` still matches an identical save.

## Increment 7 notes

- **7.1, the document, static checks and corpus** (2026-12-06). `app/hunting/document.py` (`check_hunting_query`:
  strict parsing, `lookback_hours` required and at most 720 until a setting replaces the constant in 7.3, no inputs,
  `xsiam` named as not available yet; returns the tables and columns read and the reviewer's warnings) and
  `kql_check.py` (`check_hunting_kql`). The checks work on the text with strings and comments removed: one query
  with only `let` statements before it and no final `;`; no statement starting with `.`; no `externaldata`,
  `external_table`, `evaluate`, `materialized_view`, `stored_query_result`, `search` or `find`; no `cluster(`,
  `database(`, `workspace(`, `app(`, `adx(`, `arg(` or `table(`; no wildcard in `union`; no call to a capitalised
  function that is not let-defined or one of Defender's own (`FileProfile`, `DeviceFromIP`, `AssignedIPAddresses`,
  `SeenBy`, from memory of the docs); then unknown or missing tables from `check_kql`. Multi-line strings and
  unterminated quotes are refused first, because the stripping can't be trusted past them. `kql_schema.py` gained a
  public `strip` and `SchemaCheck.table_errors`; the pipeline's behaviour is unchanged. The corpus is 9 accepted and
  33 refused queries under `api/tests/fixtures/hunting/`.
  From review (every evasion it found is now a refused corpus query or a test): a control or invisible character
  other than a newline or tab is refused, because Kusto ends a comment at a bare carriage return and a viewer may
  not, and so is a non-ASCII character outside a string; a bracket-quoted name (`['name']`) is refused unless it
  indexes a value or sits in a `dynamic(...)` literal; `union` operands are walked with bracket depth, so a wildcard
  after a parenthesised operand is caught and multiplication inside one is not a wildcard; a name opening a
  statement, a `let` value or a subquery, joined, or a `union` operand is a table whatever its case, and an error
  unless it is in the catalog or let-bound; a function call starting with `_` is refused like a capitalised one; a
  let function's parameters are neither tables nor columns; `input_schema` must be exactly the empty object schema.
  Left: a lowercase tenant function called with arguments passes as a built-in, as does a name used as a table
  outside those positions; `evaluate` refuses the local plugins too (`bag_unpack`, `pivot`), the refusal people
  will meet most, and an allowlist can follow; a column `FileProfile` adds (`GlobalPrevalence`) is reported as
  unknown, a warning for a person; no syntax is checked until the emulator (7.4); the typed catalog is left to 7.4,
  its first user. For 7.2: the row cap goes on a new line, or a query ending in a comment swallows it.
- **7.2, saved hunting queries are tools, on a fake client** (2026-12-06). Migration 0021 (`hunting_query_versions`),
  `app/hunting/saved.py` (check, save, and `hunting_tool`, the only code that hands query text to a client),
  `client.py` (`HuntingClient`, `HuntingResult`, `HuntingError`, and the disabled client used wherever none is
  configured), `factory.py` (`build_hunting_clients`, which returns none until 7.3), `explain.py` and `router.py`
  (`/api/hunting-queries`, mirroring the data query routes, with `/validate`). `SavedQueryRegistry` serves them after
  the data queries, and `build_registry(hunting=...)` takes the clients; only the worker passes any, so the API's
  registry lists and validates hunting tools and fails if one is run. The tool is `for_agents=False`: the engine
  already refuses it in a skill's `allowed_tools`. Its input is the empty object and its output
  `{query, version, platform, lookback_hours, columns, rows, row_count, truncated, untrusted: true}`; the text sent is
  the saved text, right-trimmed, then `| take N+1` on a new line, where N is the query's `limit` or
  `HUNTING_MAX_ROWS` if smaller, and `truncated` is true whenever more than N came back (unlike a data query, whose
  own limit never sets it). Returned strings lose control and invisible characters and are cut to 2,000 characters;
  nested values become their JSON text. Rows are untyped, so a workflow's reference to a row column passes the save
  check and is only resolved when it runs (a test pins that the save is accepted). Names are one namespace across
  code tools, data queries and hunting queries, checked on both saves; the pattern moved to `app/tool_names.py` so
  `app/hunting` need not import `app.workflows`. Settings `HUNTING_MAX_ROWS`, `HUNTING_TIMEOUT_SECONDS` and
  `HUNTING_MAX_LOOKBACK_HOURS` arrived here, ahead of 7.3, because the tool and the explanation need them.
  `GET /api/tools` gained `hunting_query_version`. No engine change.
  From review: a stored version becomes a tool only if it passes today's checks and this process's lookback cap
  (as a data query is re-validated), so tightening either stops older versions being sent until they are saved
  again; one result is bounded in total (50 columns a row, 1,000,000 characters of names and text, `truncated`
  when rows are dropped for it); lone surrogates are stripped and a non-finite number becomes null, because JSONB
  refuses both and the failure would have ended the run as an internal error; only nested values are JSON-encoded;
  column names that become equal once cleaned stay apart; a platform error is cleaned and cut to 500 characters
  before it becomes the step's error; an identical save is compared as parsed. Verified sound by the reviewer:
  the only `client.run(` is the saved tool's closure, the tool ignores its input and a step that passes one is
  refused on save, and the engine refuses a tool that is not `for_agents` at skill save, in the agent's tool list
  and at call time.
  From the second review: `columns_truncated` says when columns past the 50th were left out (`truncated` is about
  rows only), and "What saving approves" states every bound (rows, columns, characters a cell and in all); a stored
  version that today's checks or this process's lookback cap refuse is served as a tool that fails with the reason
  and "save it again", not dropped, so a workflow names the cause rather than an unknown tool (the API lists it
  too); half a surrogate pair anywhere in a hunting or data query document is a 422 naming the field, not a 500
  (`app/text.py` now owns the invisible-character categories for the check and the cleaning); `fork` and `facet`
  are refused, because they return several result tables and the row cap bounds one; a test walks the imports of
  `document.py` and `saved.py` to keep them off `app.workflows`; the 0021 downgrade was run once by hand.
  Left: nothing records a call or caps calls a day (7.3); the two saves check each other's names without a shared
  constraint, so two saves of one new name at the same moment, one of each kind, both succeed and the data query
  wins in the registry (pinned by a test; an advisory lock on the name in both saves would close it); a hunting
  query hidden that way still reports `hidden_by_built_in_tool: false`; a result row that is not an object is an
  internal error, so 7.3's client must keep to `HuntingResult`; no UI (7.8).
- **7.3, the Defender client, the fake security API, the factory, the call log and cap** (2026-12-06).
  `app/hunting/defender.py` (`DefenderClient`): Entra client credentials (`{login}/{tenant}/oauth2/v2.0/token`,
  scope `{graph}/.default`, the token cached until two minutes before it expires and dropped on a 401), then
  `POST {graph}/v1.0/security/runHuntingQuery` with `{"Query", "Timespan": "PT{lookback_hours}H"}` (the shape on
  Microsoft Learn, read on 2026-12-06); the answer's `schema` and `results` become `HuntingResult`, and a row or
  column that is not an object is a `HuntingError` (closing 7.2's "internal error" gap). Each wait (sign-in, query,
  each read) is bounded by what remains of one deadline, which is checked again after each chunk, so a slow answer
  can take up to about twice `HUNTING_TIMEOUT_SECONDS`; the body is capped at 32 MB and decoded once, redirects are never followed, and errors name the status, Graph's
  `error.code: message` (400) or Entra's `error` and AADSTS codes, never a credential, a description or a body.
  `factory.py` builds it when all of `HUNTING_DEFENDER_TENANT_ID`, `_CLIENT_ID` and `_CLIENT_SECRET` are set; some
  of them is `HuntingNotConfigured`, and the worker exits 2 saying which are missing. `HUNTING_DEFENDER_GRAPH_URL`
  and `_LOGIN_URL` must be origins, https unless loopback or a single-label name (a compose or Container Apps
  service); the tenant id must look like a GUID or a domain, because it becomes a path segment.
  `app/hunting/calls.py` (`CallLog`) and migration 0022 (`hunting_query_calls`): a call is recorded `running`
  before it is sent and finished `succeeded` (with the platform's row count) or `failed` (with the cleaned error);
  `HUNTING_MAX_CALLS_PER_DAY` (default 50, 0 sends none) counts every call since midnight UTC except `refused`
  ones, under `pg_advisory_xact_lock`, so two workers can't both take the last call; a refused call is recorded
  and never sent. Only a configured platform's calls are recorded: without a client nothing is sent. "What saving
  approves" quotes the cap. The fake security API (`api/stand_ins/security_api.py`, run with uvicorn on 8100)
  speaks both endpoints over synthetic `AlertInfo` and `DeviceProcessEvents` rows dated relative to now: it answers
  with the rows of the table the last statement starts with, inside the Timespan, cut by the final `| take`, and
  fails on `// fake: throttle` (429) and `// fake: refuse` (400). Tests drive the client through
  `httpx.MockTransport` and, end to end through the worker, through the fake in process; the fake was also run
  with uvicorn and queried over HTTP through the factory-built client.
  `check-portability`: the client is configured at the worker's entry point and refuses a half configuration at
  startup; the secret is a `SecretStr` and a Container Apps secret reference in the enterprise; egress must allow
  the two Microsoft hosts; managed identity is the preference (decision 24) and is a second token function, not
  built; the call log is Postgres-only (the advisory lock), which is fine for a host table.
  From review: a gzip-compressed answer was decoded twice and failed every call ("Could not reach ... DecodingError"),
  which Graph or a proxy would have shown on the first tenant call; the body is now parsed from the bytes httpx
  already decoded. A failed sign-in is `HuntingError(sent=False)`, recorded `not_sent` and not counted, so a wrong
  secret doesn't use up the day; a throttled or refused query still counts. A 401 says the token was refused and the
  next call signs in again (403 keeps the permission advice). If recording a call's outcome fails, the step keeps the
  platform's answer or error and the row stays `running`. A cap of 0 is explained as hunting off. New tests: a gzip
  answer, a body cut off at the deadline, two threads racing for the last call (it fails without the lock), midnight
  UTC with a non-UTC clock, an internal failure, and a call log that can't be written.
  Left: the fake isn't in compose (7.4 brings the emulator profile and puts the fake in front of it); nothing
  shows the call log (7.8); calls are never pruned; the tenant-only checks are listed in the handoff.
- **7.4, the emulator, synthetic Defender tables, expected results and `seed-demo`** (2026-12-06).
  The compose profile `hunting` runs the Azure Data Explorer Kusto emulator (`kustainer-linux`, about a 5 GB image
  rather than the 2 GB planned, idle at about 200 MB of memory, ready in about ten seconds; `ACCEPT_EULA=Y` accepts
  Microsoft's licence) on 127.0.0.1:8082, and the fake security API on 127.0.0.1:8100, run from the `detection-api`
  image with `api/stand_ins/` mounted read-only, so the stand-ins never enter an image. `stand_ins/defender_data.py`
  holds seven synthetic tables (`AlertInfo`, `AlertEvidence`, `DeviceProcessEvents`, `DeviceFileEvents`,
  `DeviceLogonEvents`, `DeviceNetworkEvents`, `DeviceEvents`) with every catalog column, typed by name (the typed
  catalog 7.1 deferred; from memory of the schema pages, unchecked), and a clock fixed at 2026-12-01 12:00 UTC,
  sent as `query_now`, so `ago()` and the Timespan give the same answer on every run. `stand_ins/kusto.py` loads
  them (`.create table`, `.ingest inline` as CSV) and queries over REST v1, taking the error from `@message`. With
  `FAKE_SECURITY_KUSTO_URL` the fake loads the tables on first use and applies the Timespan by prefixing
  `let T = database("NetDefaultDB").T | where Timestamp > datetime(...)` for each table whose rows reach further
  back (probed first: a `let` shadows a table, but `union withsource=` then names the operand `union_argN`, so a
  table entirely inside the Timespan is left alone); an emulator error is Graph's 400 with Kusto's message. Without
  it the fake answers from the same data. `tests/fixtures/hunting/expected/` holds each accepted corpus query's
  result worked out by hand from the data, and `tests/test_hunting_emulator.py` runs them on the emulator (skipped
  when it isn't running unless `HUNTING_TEST_KUSTO_URL` is set). Its first run found two things: the corpus query
  `let_function_with_statements` wasn't valid Kusto (a `(T: (*))` parameter can't name `Timestamp`; it now declares
  `(T: (Timestamp: datetime))`), which the static checks can't see; and `in` compares an int column with a list of
  strings by value, which the hand count for `strings_of_every_kind` had first assumed it wouldn't.
  `defender_function` is skipped there: `FileProfile` is Defender's own. Also checked by hand: the factory-built
  client against the compose fake over HTTP (the ports query matched its expected rows, a 24-hour lookback bounded
  `AlertInfo`, an unknown column came back as "refused the query (HTTP 400): ... 'Bogus'").
  `app/demo.py` (decision 28): builders (`source`, `article`, `pipeline_run`, `rule`) that `test_article_stats.py`
  now uses too, and `seed_demo`, behind `cli seed-demo`, which replaces two inactive `demo-` sources with nine
  articles dated relative to now, runs in each state that matters to the counts (a pass after a failure, a failed
  extraction, cancelled before a worker, never run) and two rules (pending, rejected), scores only its own articles
  under the latest `detection` version and removes only what hangs off its own marked sources. `tests/test_demo.py` checks
  `article_stats` over it against a hand count and that a second run replaces only the demo rows.
  From review (every hand count was confirmed): the demo's runs were `auto` and dated now, using up
  `AUTO_QUEUE_MAX_PER_DAY`, and one was left `queued`, which a worker would have taken to the model; they are
  `manual`, dated, and none is queued (article 3 is now never run, which counts the same). Its approved rule would
  have reached `sync-rules` and the export with an id that changed on every reseed, and its `rundll32.exe` value
  could make a real rule its duplicate: the rules are pending and rejected, keyed by source and article, and detect
  a made-up image name. `seed_profiles` runs only when there is no `detection` profile (it could otherwise add a
  version and unscore every real article). Demo sources are marked `{"demo": true}` and only marked ones are
  removed. The fake creates every catalog table (empty where there is no synthetic data), loads them again if the
  emulator lost them, keeps the shadows on the query's first line so error positions match, and keeps one client
  per emulator. Found while doing that: the catalog's `IdentityInfo` columns still carry the generator's markdown
  (``Timestamp` [*](#mdi-only)``), which `kql_schema._catalog` doesn't clean; the synthetic schema skips them, and
  the catalog itself is left for a change of its own, since it moves the pipeline's KQL check.
  Left: the demo dataset has no workflow runs, coverage drafts or queued runs; the emulator corpus has no refused-by-Defender
  cases (only a tenant can supply them); the synthetic column types are unchecked; the compose worker needs the
  `HUNTING_DEFENDER_*` values in `api/.env` to use the fake, which nothing sets for it.
- **7.5, alerts and detection rules: the planning pass** (2026-12-06). One code tool per platform and resource, each
  a single request recorded in `hunting_query_calls` (a new `kind` column, `query_version` null for reads) and counted
  against the same `HUNTING_MAX_CALLS_PER_DAY` as hunting queries; inputs are only enums and integers, so no free
  text reaches a platform's filter; outputs are typed, cleaned and marked `untrusted`; no next page is fetched (more
  than the limit sets `truncated`). The owner decided (2026-12-06): the tools are `for_agents=False`, like hunting
  queries, so an agent can't call them: a workflow's wiring, which a person saves, decides when the tenant is read
  and the daily cap bounds how often (a `for_each` over an agent's output can still let it pick how many reads and
  their filters, within the input's bounds, as it already can for hunting queries; a skill step may still be given
  the results); the rule tools return each rule's query text, cut at 10,000 characters and marked untrusted, because
  comparing with what the tenant already detects is why rules are read; Defender's custom detection rules may use
  Graph's beta `/security/rules/detectionRules`, isolated in one client method and listed as a tenant-only check.
  XSIAM's client lands in 7.5 on its synchronous alerts endpoint, so 7.6 adds only XQL. Sub-increments: 7.5.1 the
  Defender client's alert read and the fake's alerts_v2; 7.5.2 the `defender_alerts` tool, the call `kind` and
  registry wiring; 7.5.3 `defender_detection_rules`; 7.5.4 the XSIAM client and `xsiam_alerts`; 7.5.5
  `xsiam_detection_rules`. From Microsoft Learn (read 2026-12-06): alerts_v2 needs `SecurityAlert.Read.All`, takes
  `$filter` on `createdDateTime`, `status` and `severity` with `$top`, documents no `$orderby`, and has
  `detectorId`; the beta detection rule's `isEnabled`, `detectorId` and `lastRunDetails` were deprecated for removal
  on 2026-10-01, so 7.5.3 reads `status`, `schedule.frequency` and `detectionAction.alertTemplate`.
- **7.5.1, Defender alerts in the client and the fake** (2026-12-06). `DefenderClient.list_alerts` sends one
  `GET /v1.0/security/alerts_v2` with a `$filter` built only from known statuses (`new`, `inProgress`, `resolved`),
  severities (`informational` to `high`) and a UTC time, and `$top` one more than asked, so `Page.more` is true
  when more came back or Graph gave a next link, which is never followed; anything else is a `ValueError` before
  anything is sent. With no `$orderby` documented, the newest are put first locally; which alerts Graph returns
  when there are more is its choice. Hunting queries and alert reads share the token and the request code
  (`_call`, `_send`); a 403 names the permission the request needs. `DisabledHuntingClient.list_alerts` says
  reading alerts is not configured. `stand_ins/defender_alerts.py` serves `defender_data`'s six alerts (now one
  shared `ALERTS` list) with status, classification, determination, incident, detection source and detector, dated
  from the fake's `alerts_clock` (wall time, pinned in tests), because a read sends an absolute time; the fake's
  `alerts_v2` accepts only the client's exact filter grammar and `$top`. `tests/test_platform_reads.py`: the
  request for each filter, ordering and `more`, the shared token, each failure's message, values never sent, and
  hand counts on the fake. No tool, migration or setting yet.
  From review: alerts were sorted on the text of their time, which puts `09:00:00Z` above `09:00:00.5Z`; they are
  sorted on the parsed time, with untimed ones last. A generator of statuses was used up by the check and sent an
  empty `()` group; the values are taken once, and the filter is written from the client's own strings in its own
  order. The fake accepted any word as a status and answered 500 to an odd `$top`; it now knows only the client's
  values and refuses with a 400, and its next link (with `$skip`) can be followed. Docs that still described
  hunting only (the module docstring, the settings comment, the compose comment, the command row, the handoff) now
  mention alert reads.
- **7.5.2, the `defender_alerts` tool, the call kind and registry wiring** (2026-12-06). `app/hunting/reads.py`
  registers `defender_alerts` as a code tool (`for_agents=False`) in `build_registry`, on the worker's Defender client
  or, everywhere else, the disabled one. Input: `lookback_hours` (1 to 8760, refused above
  `HUNTING_MAX_LOOKBACK_HOURS` with nothing sent), `status` and `severity` lists of the client's own values, `limit`
  (1 to 1000, cut to `HUNTING_MAX_ROWS`). Output: the window sent (to the second), typed alerts with Graph's enum
  values kept as text, `truncated` and `untrusted`; titles are cut at 2,000 characters, the alert's URL at 400, other strings at 200, lists
  at 50 items, the whole at 1,000,000 characters; who an alert is assigned to is left out. Migration 0023 adds
  `kind` (`hunting_query`, `alerts`, `detection_rules`; existing rows are hunting queries) and `request` (the read's
  input) to `hunting_query_calls` and lets `query_version` be null for anything but a hunting query; its downgrade
  deletes the reads' rows (run once by hand). `calls.py` `recorded` holds the start-send-finish both kinds of tool
  use, and `cleaning.py` the cleaning both use, moved out of `saved.py` (`clean_cell` gained a `limit` whose default is the old cut). The cap's messages, and the
  "What saving approves" notice, now say
  "security platform calls". Saving a workflow checks a step's input only by JSON type (the engine's rule), so an
  unknown status fails when the step runs, not when the workflow is saved. No saved query in the local database
  used the name.
  From review: "What saving approves" still told a hunting query's reviewer that the day's calls belonged to hunting
  queries alone; it names the platform reads too, as do the settings rows in the handoff and `api/.env.example`.
  "An agent can't choose when or how often" overstated `for_agents=False`: a `for_each` over an agent's output can
  still pick how many reads run and their filters, within the input's bounds and the daily cap, as it can for
  hunting queries; the docstring and the decision now say so. Tests added for the output budget setting
  `truncated` and for `reads.py` never reaching `app.workflows`. Left: an unknown enum value in a step's input is
  still refused only when the step runs (checking literal inputs against a tool's model on save is an engine change).
- **7.5.3, `defender_detection_rules`** (2026-12-06). `DefenderClient.list_detection_rules` sends one
  `GET /beta/security/rules/detectionRules?$orderby=lastModifiedDateTime desc&$top=N+1` (Microsoft Learn's list page,
  read 2026-12-06: permission `CustomDetection.Read.All`; `$top`, `$skip`, `$filter`, `$orderby` and `$select`
  documented; no paging shown) and puts the most recently changed first, by creation where a rule was never changed. The tool (`reads.py`, `for_agents=False`, kind `detection_rules`) takes only
  `limit` (1 to 1000, default 200, cut to `HUNTING_MAX_ROWS`) and returns each rule's id, name, description, status,
  frequency, alert title and severity, tactics and techniques (from `alertTemplate.tactics`), times, and its KQL cut
  at 10,000 characters with `query_truncated` (the owner's decision); who created or changed a rule is left out. The
  two read tools now share `_read` (record, and clean an error) and `_within_budget`. `stand_ins/defender_rules.py`
  holds four rules over the synthetic tables, covering each status, with `cd0001` the detector of alert da0004; the
  fake's `detectionRules` takes `$top` and `$skip` only, with the client's `$orderby`.
  From review: a number or `true` where Graph puts a list of tactics or techniques crashed the step after the call
  was counted; it is read as no tactics. A `queryText` that isn't text was stored as Python's rendering of it; it is
  stored as no query. Only `$top` was sent, so with more rules than the limit the tool kept whichever Graph sent
  while saying "most recently changed first"; it sends the documented `$orderby` (and the fake refuses a read without
  it). A rule with no `lastModifiedDateTime` sorted last; it ranks by `createdDateTime`. `cd0001`'s alert title is now
  its alert's. Tests added: exactly 10,000 characters is kept whole, odd shapes, the ranking, and that the fake's rule
  queries pass `check_hunting_kql`. Docs that named only the alert read now name both.
- **7.5.4, the XSIAM client and `xsiam_alerts`** (2026-12-06). Palo Alto's "make your first API call" page (read
  2026-12-06) gives the advanced key: a 64-character nonce, the time in whole seconds times 1,000, and
  `Authorization` the hex SHA-256 of key + nonce + timestamp, with `x-xdr-auth-id`, at `https://api-<fqdn>`. The v2
  alerts reference page could not be read (moved; search results confirm `POST /public_api/v2/alerts/
  get_alerts_multi_events`, filters ANDed, `severity` `in`; the legacy v1 page gives `creation_time` `gte`/`lte` and
  at most 100 a call), so the body and the alert properties are from those and memory, and every one is a
  tenant-only check in the handoff. `XsiamClient.list_alerts` sends one signed POST (`search_to` = the limit; `more`
  from `reply.total_count`), sorts newest first by `detection_timestamp`, and refuses a status filter: XSIAM's
  status values are unknown, so `xsiam_alerts` takes `lookback_hours`, `severity` (informational to critical) and
  `limit` (1 to 100). Its output keeps `resolution_status` as text, the case, source, host and technique ids (parsed
  from `mitre_technique_id_and_name`), and leaves out the user. `HUNTING_XSIAM_URL`, `_API_KEY_ID` (letters, digits
  and dashes: it is a header) and `_API_KEY` are all or none, the URL an origin under the same rule as Graph's.
  `XsiamClient.run` refuses with `sent=False`, since XQL comes in 7.6. The request code (deadline, size cap, no
  redirects) moved from `defender.py` to `transport.py` for both clients. The fake checks the key's hash, a
  timestamp within five minutes and the exact body; `stand_ins/xsiam_data.py` holds six alerts. Portability: a
  new egress host (the tenant's API origin) and a new secret (the key, a Container Apps secret reference) for the
  worker only; the worker's clock must be right, since the key's hash includes it. Observed: the factory-built
  client against the fake over HTTP, and a wrong key's 401 naming the settings, not the key.
  From review: a huge or non-finite `detection_timestamp` broke the sort with an internal error; such alerts sort
  last. `\d` matched non-ASCII digits, so a tenant string could pass as a technique id; ids are ASCII only. The read
  filters on `creation_time` but reported `detection_timestamp` as `created_at`; the field is `detected_at`, and
  whether the two can differ is a tenant check. The alert tools' window and lookback check are one `_window`. The
  fake's checks are readable again and refuse a boolean or non-ASCII number; it checks the key's timestamp against
  its own `wall_clock`. Tests added for a reply longer than asked for, `Retry-After`, the lookback cap and the day's
  calls on `xsiam_alerts`, and both platforms configured together. Docs that listed the reads now name
  `xsiam_alerts`.
- **7.5.5, `xsiam_detection_rules`** (2026-12-07). Palo Alto's reference pages could not be read (the Stoplight
  pages answer 404, the docs site "Page Not Found"), so the request and the rule properties come from Palo Alto's own
  XSOAR integration (`demisto/content`, `Packs/CortexXDR/Integrations/CortexXDRIR` at commit 74d3abf, 2026-11-04):
  `get_correlation_rules` POSTs `{"request_data": {"filters", "search_from", "search_to", "extended_view"}}` to
  `/public_api/v1/correlations/get` and reads a top-level `objects` (its tests mock `{"objects": [...]}`, and
  `{"objects": [...], "objects_count": N}` for a delete); `xdr-correlation-rule-list` lists the properties;
  severities are `SEV_010_INFO` to `SEV_050_CRITICAL`; `mitre_defs` is `{"TA0005 - Defense Evasion": ["T1014 -
  Rootkit"]}`. XSIAM's rules are read as its correlation rules, its XQL detections and the counterpart of Defender's
  custom rules; BIOC rules (`/bioc/get`) are left for a later read. `XsiamClient.list_detection_rules` sends one
  signed POST with no filter and `search_to` one more than the limit (1 to 100, as for alerts: no larger page is
  documented, so a limit of 100 asks for 100), keeps XSIAM's order (no sort is documented and no property says when a
  rule changed), reads the rules at the top level or under `reply`, and says `more` when more came back or
  `objects_count` is larger than the page. The tool (`reads.py`, `for_agents=False`, kind `detection_rules`) takes
  only `limit` (default 100, cut to `HUNTING_MAX_ROWS`) and returns each rule's id, name, description, `enabled`,
  severity, execution mode, schedule, search window, action (`ALERTS`, or a write to its dataset), dataset, alert
  name and category, tactic and technique ids
  parsed from `mitre_defs` (ASCII only, once each), and its XQL cut at 10,000 characters with `query_truncated`;
  alert field mappings, lookups and the drilldown query are left out. Both XSIAM reads share the client's `_post` and
  its failures, which name what was read. `stand_ins/xsiam_rules.py` holds four rules, one disabled, one real-time,
  with `3003` the rule behind alert x1006; the fake's `correlations/get` takes only the client's body. The XQL in
  them is not checked: nothing checks XQL until 7.6. With this, 7.5 is built.
  From review: the client read the rules from `reply.objects`, an inference from the alert endpoint; the
  integration's tests put `objects` and `objects_count` at the top level, so the client reads them there (and still
  under `reply`, which costs nothing), and the fake answers top-level. With `search_to` exactly the limit, `truncated`
  rested on `objects_count` being the tenant's total; the read asks for one more, as Defender's does, and only a
  limit of 100 still rests on the count. Technique ids were capped before duplicates were dropped, so a technique
  under several tactics could crowd out the rest; they are deduplicated first. `action` is returned, since a rule
  that writes to a dataset raises no alert. Tests added for both answer shapes, a longer page with a small count, and
  the repeated technique.
- **7.6, XQL hunting queries: the planning pass** (2026-12-08). Palo Alto's XQL reference pages could not be read
  (Stoplight answers 404, the docs site "Page Not Found"), so the API comes from Palo Alto's own XSOAR module
  (`demisto/content`, `Packs/ApiModules/Scripts/CoreXQLApiModule/CoreXQLApiModule.py` at commit 1dc52e5,
  2026-08-27, and its tests), and the XQL grammar from memory and that module's built-in queries: every one of them
  is a tenant-only check. Settled:
  - *One call per run.* A run is one `hunting_query_calls` row and one call against `HUNTING_MAX_CALLS_PER_DAY`.
    Inside it the client sends one signed `POST /public_api/v1/xql/start_xql_query` with
    `{"request_data": {"query", "timeframe": {"relativeTime": lookback_hours × 3,600,000}}}` (answer
    `{"reply": "<query id>"}`), then polls `POST /public_api/v1/xql/get_query_results` with
    `{"request_data": {"query_id", "pending_flag": true, "format": "json"}}` until `SUCCESS` or `FAIL`; `tenants` is
    never sent. All requests share one deadline of `HUNTING_TIMEOUT_SECONDS`; polls start a second apart and double to
    at most five, never past the deadline, with the sleep injected so tests never wait. At the deadline the step fails
    and the call counts, saying the query may still be running on the tenant and using quota (no cancel is known).
    "Reached max allowed amount of parallel running queries" becomes a message of its own and counts, as a throttled
    Defender query does.
  - *Lookback* is sent as `relativeTime`, like Defender's `Timespan`, as XSOAR sends it.
  - *Row cap.* The text sent is the saved text, right-trimmed, then `| limit N+1` on its own line, with N at most 999
    for XSIAM: above 1,000 results XSIAM answers with a `stream_id`, which is never read (one that comes back fails
    the step, asking for fewer rows). `HuntingResult` gains `more`, set when `number_of_results` is larger than the
    rows returned and folded into `truncated`. Columns come from the rows' keys in first-seen order, typed by the JSON
    type of the first value that isn't null. A `FAIL` becomes "XSIAM could not run the query: …", cleaned and cut.
  - *The check* (`xql_check.py`, `check_hunting_xql`) is lexical like `kql_check.py`, with the same result shape, and
    its stages are an allowlist (`dataset`, `preset`, `filter`, `fields`, `alter`, `comp`, `sort`, `limit`, `dedup`,
    `join`, `union`, `bin`, `top`, `arrayexpand`, `windowcomp`, `replacenull`). `target` (a write), `call` (a saved
    query), `config` (`config timeframe` would override the lookback) and `datamodel` are refused anywhere with a
    reason of their own, any other stage as unknown. Strings are double-quoted on one line, comments `//`; block
    comments, backticks, single quotes, `\"` and non-ASCII outside a string are refused, so XSIAM and the checks
    can't disagree about where a string ends. One query, no `;`, starting with `dataset` or `preset`. Fields are
    lowercase words that are not keywords, functions, qualified names, datasets or the query's own aliases.
  - *The catalog* (`xql_catalog.py`) is synthetic and unchecked: `xdr_data` only, with `_time`, `_insert_time` and the
    fields the XSOAR module's built-in queries name. No presets. `TELEMETRY_TABLES` is Defender's, so XSIAM queries get
    no inventory warning.
  - *The corpus* is `api/tests/fixtures/hunting/xsiam/{accepted,refused}/*.xql` (`// datasets:`, `// refused:`), apart
    from the KQL corpus so that `expected/` stays Defender's.
  - *The fake* gains both XQL endpoints: PENDING on the first poll of a query, then SUCCESS with synthetic `xdr_data`
    rows inside `relativeTime`, cut by the final `| limit`; markers fail it as Defender's do. Nothing evaluates XQL
    locally, so a wrong query can pass; the handoff says so. No setting, host, secret, migration or engine change.
  - *Proposed by default, for the owner to change:* an unknown XSIAM dataset is an error for a person too (decision
    22), and a developer adds a dataset and its fields to the catalog when the enterprise needs one (XSIAM datasets
    differ by tenant, each integration adding its own `*_raw`); and "corpus queries with canned results" means the
    fake answers every query from one synthetic `xdr_data`, with no hand-counted result per corpus query, since
    nothing local can check one; the hand counts cover the fake's answers, which test the client, the tool and the
    call log.
  - Sub-increments: 7.6.1 the check, the catalog and the corpus (the document still refuses `xsiam`, because
    `text_sent` would still append KQL's `| take`); 7.6.2 the document accepts XSIAM, with `row_limit`, `text_sent`
    and the explanation; 7.6.3 `XsiamClient.run` (start, polling, deadline, results, `HuntingResult.more`); 7.6.4 the
    fake's XQL endpoints and synthetic `xdr_data`, run through the worker. Storing XSIAM's query id and `query_cost`
    on the call row is left out of 7.6.
- **7.6.1, the XQL check, the catalog and the corpus** (2026-12-08). `app/hunting/xql_check.py` `check_hunting_xql`
  and `app/hunting/xql_catalog.py` as the planning pass describes; no network, database, setting or document change.
  A backslash inside a string takes the next character with it and `\"` is refused, so a string ends in the same place
  whether or not XQL treats backslash as an escape, and Windows paths (`"C:\\Users\\"`) still pass. Stage names and
  denied words are compared without case. Datasets are listed in the order written. The corpus holds 7 accepted and 31
  refused queries (`tests/test_hunting_xql_check.py`); the fake's correlation rules 3001 to 3003 pass and 3004 is
  refused for `cloud_audit_logs`, which the catalog doesn't have.
  From review (no bypass found under the grammar assumed): if XQL has triple-quoted strings, `"""X"Y"""` read as an
  empty string and an opening quote, which hid a `| target`; two strings side by side are refused, which removes every
  such form and costs at most a rare false refusal if XQL escapes a quote by doubling it. A backslash ending a line
  carried a string onto the next; refused. `dataset = a, b`, `union (name)` and a join subquery that doesn't start with
  `dataset` or `preset` named a dataset the check didn't read, which left only an unknown-field warning for a person;
  each is an error. A catalog dataset with no fields yet crashed the check; it reads as one with no fields. An alias
  hid its word before it was made (`filter bogus = 1 | comp count() as bogus`); it counts only from where it is made.
  A denied word after `->` is a JSON key, never a stage, and is allowed there. Documented: a field whose name starts
  with a capital is never reported, and a joined subquery's fields are checked against every dataset the query reads.
  Cases added to the corpus for each.
- **7.6.2, the document accepts XSIAM** (2026-12-08). `check_hunting_query` checks the text as XQL for `xsiam` and as
  KQL for `defender`; an unknown XSIAM field names "the synthetic XSIAM catalog (unchecked)" and, as for Defender, is a
  warning for a person and an error for the assistant. The telemetry inventory is Defender's: an XSIAM query gets no
  inventory warning, and "What saving approves" gives its datasets `collected: null`. `saved.py` holds XSIAM to 999
  rows (`PLATFORM_MAX_ROWS`) and `text_sent` ends XQL with `| limit N+1` on its own line, KQL still with `| take
  N+1`. The first notice says an XSIAM query uses the tenant's XQL compute units and that one still running when the
  step's time is up is not cancelled. A saved XSIAM query is listed as a tool; a step that calls it fails with
  "XQL hunting queries are not built yet; nothing was sent" and is recorded `not_sent`, until 7.6.3. Tests: the
  document's two platforms, the unknown-field rule, the validate route's explanation, the save and the tool list, a
  denied stage refused on save, the 999 cap, and the not-sent call. No UI reads `collected` yet (7.8).
  From review: an unclosed `(` put the appended `| limit` inside a subquery, leaving the outer query uncapped (or a
  syntax error that would still use a counted call); `check_hunting_xql` refuses unbalanced parentheses. The
  explanation's `row_cap` reported `HUNTING_MAX_ROWS` while XSIAM is held to 999; it reports the platform's cap
  (`platform_row_cap`), the same for Defender. A version saved now starts sending when 7.6.3 ships, without another
  review, so the explanation says XQL is not sent yet and that the text shown is what will be sent, and 7.6.3 must
  keep `text_sent` unchanged for XSIAM. Tests added for a registry with both clients (only XSIAM's is called) and for
  an XSIAM query with no XSIAM client (not configured, nothing recorded).
- **7.6.3, `XsiamClient.run`** (2026-12-08). As the planning pass describes: one signed `start_xql_query` with
  `{"query", "timeframe": {"relativeTime": lookback_hours × 3,600,000}}`, then `get_query_results` with
  `{"query_id", "pending_flag": true, "format": "json"}` until `SUCCESS` or `FAIL`. One deadline covers every request;
  after a `PENDING` the client sleeps 1, 2, 4, then 5 s at most (`FIRST_POLL_SECONDS`, `MAX_POLL_SECONDS`, the sleep
  and clock injected), never past the deadline, and fails there saying the query may still be running and using
  quota. A query id may come as text or a number. `FAIL` reads `error` (text, or an object as `key: value` pairs) or
  `error_message`; a `stream_id` fails asking for fewer rows; an answer without rows or a known status fails. The
  XSOAR module's "reached max allowed amount of parallel running queries" becomes "XSIAM is already running as many
  queries as it allows", whatever the status. Columns are the rows' keys in the order first seen, each typed by the
  JSON type of its first value that isn't null (`string`, `number`, `boolean`, `object`, `array`, or `null`).
  `HuntingResult.more` is set when `number_of_results` is larger than the rows sent, and `hunting_tool` reads it as
  `truncated`. The alert and rule reads now share `_signed` with XQL; their messages are unchanged (`_Read` gained
  the plural and the role's access, so XQL reads "throttling XQL queries" and "its role needs to run XQL queries").
  `text_sent` is unchanged, as 7.6.2's review required, and the explanation's "not sent yet" notice is gone. Tests
  (`tests/test_xsiam_xql.py`, MockTransport and a fake clock): the signed requests and their bodies, the backoff, the
  deadline without waiting past it, `more`, each failure's message without the key, and a saved XSIAM query run
  through the tool (output and call `succeeded`), a failure (call `failed`), and `more` as `truncated`.
  From review: a poll cut off by the deadline inside the request failed with the transport's "did not answer in
  time", losing the note that the query may still be running (about one timed-out run in twenty); and any other poll
  failure (a 429, a 500, a dropped connection) never said the query had been started. A failed poll now gives the
  deadline message when the deadline has passed, and otherwise its own message plus "The query was started and may
  still be running on the tenant." The test clock now charges each request's time to the deadline, which is how the
  gap got through, and a numeric query id is tested. CLAUDE.md says the fake has no XQL endpoints until 7.6.4. A
  throttled poll is not retried, as planned; the handoff lists it with the tenant checks.
- **7.6.4, the fake's XQL endpoints** (2026-12-08). `stand_ins/xsiam_events.py`: ten `xdr_data` events over the
  event types the XSOAR module's built-in queries use (its DNS query reads `event_type = STORY`), on the synthetic
  alerts' hosts, every row with every field, `_time` in milliseconds back from `defender_data.NOW`. The fake's
  `start_xql_query` and `get_query_results` check the key and take only the client's bodies; no XQL is evaluated: the
  first poll answers PENDING, the next SUCCESS with the rows inside `relativeTime`, newest first, cut by the final
  `| limit N`, and a query on another dataset FAILs. `// fake: refuse` (FAIL), `throttle` (429 to the start),
  `parallel` (the parallel-queries error) and `slow` (PENDING for ever) cover the client's failures. Tests in
  `tests/test_xsiam_xql.py`: the fake's answers against hand counts, each marker's message, a wrong key and a body it
  doesn't understand, every accepted corpus query reaching SUCCESS (the plumbing only), a workflow running a saved XQL
  query through the worker (output and call `succeeded` with 7 rows), a smaller limit giving `truncated`, and a
  refused query counting toward the day's cap. Checked by hand: the factory-built client against the fake under
  uvicorn over HTTP, 7 rows after one real one-second poll, and the refuse marker's message. With this, 7.6 is built;
  everything about XQL remains a tenant check (the handoff lists them), and nothing local evaluates it.
- **7.7, typed inputs: the planning pass** (2026-12-08). Decision 23, for Defender XDR. Settled:
  - *Rendering.* Each input is one line, `let <name> = <literal>;`, in the schema's property order, ahead of the
    reviewed body, which is never edited; the text sent is the lets, the saved text right-trimmed, then `| take N+1`
    on its own line. A query without inputs sends exactly what it sends today, as 7.6.2's review required. Literals:
    a string (and a string enum) as a KQL verbatim string, `@"…"`, each `"` doubled (no backslash escapes, so one
    rule to trust); an integer as `long(N)` inside ±(2^63−1) (−2^63 is left out: it may parse as minus an overflow);
    a boolean as `true` or `false` (a bool is never an integer). A string holding a control, format or separator
    character (newline and tab included), half a surrogate pair, ``` or ~~~, or more than its `maxLength`, is
    refused and nothing is sent; non-ASCII text is allowed. Every written string must look like one closed string to
    the checks' own lexer (`strip`). At run time the whole text sent is checked again and must read the same tables;
    defence in depth, since the escaping is the boundary and the emulator proves it.
  - *Schema rules* on top of `check_schema`: at most 10 inputs, each `string`, `integer` or `boolean` and required; a
    string needs a `maxLength` of at most 1,000 or an `enum` whose values pass the value rules. No `number`,
    `datetime`, nested object or optional input in 7.7.
  - *Names*: a lowercase letter then up to 39 lowercase letters, digits or underscores (so never one of Defender's
    PascalCase columns or a capitalised function), not a KQL word (`RESERVED`); the body may not bind it again or
    call it, and must read it at least once (an unused input is an error: a reviewer would think it filters). A
    lowercase name the body uses but doesn't declare can't be told from a built-in by a lexical check; it fails on
    the platform, as a counted call.
  - *Where it lives*: `app/hunting/inputs.py` (`check_input_schema`, `literal`, `render_lets`, `neutral_lets`,
    `template_lets`). `check_hunting_query` will check `neutral_lets + body`, the shape that is sent, so no check
    changes. "What saving approves" shows the template (`let host = <host>;`) with an `inputs` list (type,
    constraints, how each is written) and a notice that values come from the calling step, which may be wired from
    a model.
  - *Audit*: a call with inputs records `request = {"inputs": {...}}` in `hunting_query_calls` (the only record of
    the values: step results don't store a step's input), and the tool's output gains `inputs`.
  - *XSIAM* refuses inputs: XQL has no `let` to bind them to, so a value would have to be spliced into the query.
  - *Proposed by default, for the owner to change*: XSIAM refuses inputs in 7.7; lists of values for `in (…)` come as
    7.7.4 (`array` of string or integer, at most 100 items, written with `pack_array`); the values a run used are
    recorded in the call row and the output (tenant- or article-derived strings then stay in the database, as outputs
    already do); changing a query's inputs while workflows call it is a notice naming them, not a block.
  - Sub-increments: 7.7.1 the renderer, the schema rules and the emulator proof (no document change); 7.7.2 saved
    Defender queries take inputs (document, tool, run-time re-check, audit, explanation, refused versions); 7.7.3 end
    to end on the emulator through the fake, and a model step's hostile output wired into the input through the
    worker, with the tenant checks in the handoff; 7.7.4 lists of values.
- **7.7.1, the renderer, the schema rules and the emulator proof** (2026-12-08). `app/hunting/inputs.py` as above; the
  document still refuses inputs. Tests: `tests/test_hunting_inputs.py` (each schema refusal, the literals and their
  bounds, missing and extra values, and 24 hostile strings, each written as one closed string that leaves the
  checks' tables and columns unchanged, or refused), and on the Kusto emulator (`tests/test_hunting_emulator.py`):
  every hostile string printed back exactly and typed `string`, the int64 extremes as `long` and booleans as
  `bool`, and an input filtering `DeviceProcessEvents` to the hand-counted 2 rows while injection-shaped values
  match none. Found while building: the checks refuse ``` and ~~~ anywhere, a string included, so a value holding
  either is refused when written rather than at the run-time re-check.
  From review (no value escapes its literal: the emulator round trip and the lexer agree for every case tried): the
  "may not bind it again" rule missed `parse … with … host`, tuple assignment (`summarize (T, host) = …`,
  `extend (a, host) = …`), `with_itemindex=host`, `range host`, and `as` with options (`as hint.materialized=true
  host`); each is caught now. The "must read it" rule counted parts of hyphenated operators (`make` in
  `make-series`, `away` in `project-away`) and operator words (`filter`, join kinds such as `leftouter`, `has_cs`)
  as reads, so an unused input passed; a word joined by `-` is no read, and those words are reserved. `pattern`,
  `minLength`, `minimum` and `maximum` passed `check_schema` but were never enforced when writing a value; they are
  refused on a hunting query input until they are. A value the query doesn't take named the caller's key in the
  error, which a model may have chosen; the error now gives only how many. Tests added for each, for more
  line-separating characters (VT, FF, NEL, U+2029) and a lone surrogate, and for ordinary reads that must pass
  (`host==x`, `!=`, `in~ (host)`, `extend copy = host`, `$left.DeviceName =~ host`, `take port`). For 7.7.2: a stored
  document is JSONB, which may reorder a schema's properties, so the template a reviewer sees and the lets a run
  sends must both be built from the stored version (the lets are independent, so the order changes no meaning).
- **7.7.2, saved Defender queries take inputs** (2026-12-08). `check_hunting_query` runs `check_input_schema` and checks
  the KQL as it will be sent, with `neutral_lets` ahead of it, so no check changed; XSIAM refuses a schema with
  inputs. The `let` lines are written in the order of the inputs' names, not the schema's: a stored document is JSONB,
  which may reorder keys, and sorting keeps the template a reviewer saw and the lines a run sends alike. The tool's
  input model comes from the schema (`model_from_schema`, so the runner refuses a missing, extra, too long or
  mistyped value before anything runs); `run` writes the values with `text_sent(query, settings, values)` (a value
  the renderer refuses fails the step with "…; nothing was sent." and records nothing), checks the whole text again
  (refused, or reading other tables than the reviewed text: "The input values changed what the query reads; nothing
  was sent."), records `request = {"inputs": …}` on the call, and returns `inputs` in its output (`{}` without any).
  A refused version builds its input model from the stored schema when that still makes one, otherwise one that
  takes anything, so a step passing inputs reaches the refusal's reason. "What saving approves" shows `sent` as the
  template (`let host = <host>;` lines, the text, the cap; the exact text when there are no inputs), an `inputs` list
  (name, type, description, constraints in words, how a value is written), a notice that the values come from the
  calling step, which may be wired from a model's output, are only ever literals and are recorded (a string input
  can still choose what it compares with, such as a regular expression or a column given to `column_ifexists`), and,
  when the inputs differ from the latest version's and workflows or skills call it, a notice naming them. Decision
  23 now reads Defender only. Tests: the document's acceptance and refusals, a workflow through the worker sending
  `let host = @"ws""fin\07";` and `long(4444)` ahead of the text and recording the values, the explanation's
  template and inputs, the change notice, a workflow missing a required input refused at save, values the renderer
  or the input model refuse never sent or recorded, the re-check catching a broken renderer, and a refused version
  reached with inputs.
  From review (no blocking or important finding: rendering, the re-check, recording and the input model hold): the
  change notice compared whole schemas, so editing only an input's description or the order of `required` was called
  a change of inputs; it compares what a caller must pass (each input's type, enum and length, and which are
  required). Enum values were listed unquoted, so `"a, b"` read as two; they are quoted in the explanation and in the
  renderer's error. Tests added: names whose schema, JSONB and sorted orders differ, to show the template and the
  text sent agree; an out-of-range integer, which the input model passes and the renderer refuses, never sent or
  recorded; a value outside an enum refused by the input model; a stored version whose schema no longer makes a model
  still reaching its refusal's reason; edits that leave the inputs alone giving no change notice. CLAUDE.md and the
  comment on `hunting_query_calls.request` now say it may hold a hunting query's input values, strings a model may
  have chosen.
- **7.7.3, end to end on the emulator, and the injection path** (2026-12-08). On the Kusto emulator
  (`tests/test_hunting_emulator.py`), a saved query with a `host` input runs through the tool, the Defender client
  and the fake security API: `WS-FIN-07` returns the two hand-counted rows (`powershell.exe`, `rundll32.exe` in the
  last 24 hours), and four injection-shaped values (a closing quote and `or`, `or 1 == 1`, `*`, and a quote then a
  second statement reading `DeviceNetworkEvents`) return none; each call is recorded `succeeded` with its value.
  Through the worker without the emulator (`tests/test_hunting_queries.py`), a skill step's output, scripted to the
  same hostile string, is wired into the hunting step's input: the text sent is that value as one verbatim literal,
  and the call records it; a scripted value holding a line break fails the run with "nothing was sent", and nothing
  is sent or recorded. The checks only a tenant can make are in the handoff ("Hunting query inputs on a tenant").
  With this, 7.7 is built for scalar inputs; 7.7.4 (lists of values) is next if wanted.
- **7.7.4, lists of values** (2026-12-08). An input may be an `array` of strings (each with a `maxLength` of at most
  1,000 or an `enum`) or of integers, with `minItems` of at least 1 (an empty list would match nothing) and a `maxItems`
  of at most 100; booleans, nested lists and the constraint keywords not yet enforced are refused on the items too.
  A list is written as `pack_array(...)` of its items' own literals, so it needs no escaping rule of its own; an
  item the renderer refuses names its place (`input.hosts.1: …`). Added beyond the plan: all of a query's inputs may
  add at most 21,000 characters to it (`MAX_INPUT_CHARS`, each `let` line whole, a string at twice its length
  since every `"` may be doubled), since a list of 100 strings of 1,000 characters would otherwise add about 200 KB to the text sent; a
  schema whose inputs could exceed it is refused at save. The explanation describes a list (its bounds, each item's
  constraints, and that it is written as `pack_array(...)` for `x in (name)`), and the change notice counts a list's
  bounds and items. On the Kusto emulator: a list of 30 hostile strings comes back exactly, items typed `string`,
  integers `long`; `DeviceName in~ (hosts)` returns the hand-counted 4 and 2 rows, and a hostile list none;
  `445 in (ports)` is true and `22 in (ports)` false. Through the tool: the list is sent as `pack_array(@"ws-1",
  @"ws""2")` and recorded; the input model refuses an empty, too long or non-list value. With this, 7.7 is built.
  From review (no list value escapes its literal or changes what the query reads): the budget as first written,
  20,000 characters of literals, refused ten 1,000-character strings (20,030), a schema 7.7.2 accepted, so a version
  already saved would have been refused when run; the budget now counts each `let` line whole and is 21,000, above
  the 20,520 the largest scalar schema can write. `pack_array` of 100 arguments was unproven (some variadic functions
  cap their arguments); the emulator shows it holds 100 strings and 100 integers, and the handoff lists it for the
  tenant. Tests added for items the renderer refuses (a boolean, ±2^63, a float or null in an integer list, a nested
  list, a tuple or list subclass as the value, a value outside an item enum), the largest scalar schema within the
  budget, and which edits to a list are a change of inputs (an item's length or `maxItems`, not an item's
  description).
- **7.8, library pages and editor: the design pass** (2026-12-08, `ui-designer` with `design-ui`). A detection engineer
  decides whether this exact text may run against the live tenant, so a query's overview leads with the text sent
  (full width, never clamped or wrapped, scrolling sideways in its own block), then the warnings about that text (its
  `query: ` prefix dropped), then the facts in a fixed order: inputs (and how each value is written), what it reads
  (a table outside `TELEMETRY_TABLES` tagged in words; none for XSIAM), the time range, rows and timeout, who calls
  it (only a workflow's fixed step), and the notices about running any hunting query. Platform is words only. The
  editor (7.8.2) is a form, not JSON: the query is a real multi-line code field (`wrap="off"`, a character count of
  8,000), scalars are native inputs, the input schema a small JSON field whose errors are placed on a line with
  `jsonLocate.ts`; errors route to their field by the first segment of the path; unknown keys of a loaded document
  are kept and sent so the server names them; the data query editor's checking, leave guard and save handling are
  reused, with "What saving approves" beside the form from 1000 px (the text sent folded there, since the query is on
  screen). Open for 7.8.2: the inputs-change notice is a sentence in `notices`; an `inputs_changed` flag on the
  explanation would let the editor put it first without matching its wording.
- **7.8.1, the library section and the read-only page** (2026-12-08). `api.ts` (`listHuntingQueries`,
  `getHuntingQuery`, `listHuntingQueryVersions`, `checkHuntingQuery` and the types), `huntingQueryHref` and the route
  `/library/hunting-queries/:name[/versions/:n]?view=overview|json|history`, a "Hunting queries" table in the library
  (platform as words, matched by the filter), `HuntingQueryPage.tsx` (built from the data query page: header with the
  platform, lookback and version, a line saying it runs against the live tenant and agents can't call it, banners for
  a hidden name and an older version, and a version today's checks refuse) and `HuntingExplanation.tsx`, shared with
  the editor. No Edit or New yet (7.8.2). Tests in `src/workflows/HuntingQuery.test.tsx`: the library lists both
  platforms and filters by one; the overview shows the text sent first as a `pre`, the warning without its prefix,
  the uncollected table, how an input is written and the caller link; a refused older version, its history and
  JSON; an XSIAM query with no inventory tag and no inputs. Seen in headless Edge at 1280 and 600 px with a saved
  Defender query taking a string and a list (removed from the development database afterwards).
- **7.8.2, the editor** (2026-12-08). `HuntingQueryEditor.tsx` at `/library/hunting-queries/:name/edit[?from=N]` and
  `/library/new/hunting-query`, with Edit on a query's page and "New hunting query" in the library: a form, as the
  design pass chose. Name (a new query only), description, platform (Defender XDR (KQL) or XSIAM (XQL)), lookback,
  an optional row limit, the query as a multi-line code field (`wrap="off"`, a count of 8,000), and the input schema
  as a small JSON field, hidden for XSIAM but kept (saving then refuses it, so switching back loses nothing). The
  form is one object of strings; the document sent is built from it with the keys the form has no field for, so
  the server names them; numbers are sent as numbers when whole and as typed otherwise, for the server to say
  what's wrong. The data query editor's machinery is reused: the check 400 ms after typing stops, answers kept with
  the form they were for, the leave guard, the taken-name, 422 and 409 handling, the older-version banner. A refused
  save lists the problems at the top (focused) and puts "Problem: …" under each field by the first segment of its
  path (an input schema's error with an "Inputs line N" link); live problems stay in the explanation column.
  "What saving approves" sits beside the form from 1000 px with the text sent folded. The explanation gained
  `inputs_changed` (true when saving changes what callers must pass), so the editor shows that notice first without
  matching its wording; the notice stays in `notices`. Tests in `src/workflows/HuntingQuery.test.tsx`: the live
  warning while typing with no focus change and the exact document a save sends (the query one multi-line string);
  a refused save's problems under the inputs and lookback fields with focus on the heading and the edit kept; an
  edit keeping an unknown key and putting the inputs change first; XSIAM hiding the inputs without losing them; and
  `inputs_changed` in the API tests. Seen in headless Edge at 1400 and 800 px with a saved Defender query (removed
  afterwards); the platform labels were shortened after the screenshot showed the long ones cut off. The pattern
  is recorded in `.interface-design/system.md`. With this, 7.8 is built; 7.9 wires the assistant's
  `hunting_query` drafts into this editor with `?draft=`.
  From review (no blocking defect): a new query switched to XSIAM kept the template's `host` input in the hidden
  field, so saving was refused with no way out but switching back and clearing it by hand, and the "Inputs line"
  link focused the hidden field; while XSIAM hides inputs that are still there, a "Remove the inputs" button clears
  them, and the link is not offered. Keys the form has no field for were kept but couldn't be removed, and the
  server refuses unknown keys, so such a document could never be saved; they are listed under the form, each with
  Remove (stored versions never hold them, since saving stores the model's dump; a 7.9 draft might). The change of
  inputs notice was shown first and again among the notices; it is shown once, and only when editing a saved query
  (a new query on a taken name was shown another query's). Invalid text areas and the platform select now get the
  red border inputs had. Tests: the unknown key refused, removed and then saved (the exact document), an untouched
  edit and a typed-then-deleted one offering no save, and XSIAM's inputs removed and saved as none.
- **7.9.1, the assistant drafts hunting queries** (2026-12-08). Two host tools in `app/workflows/hunting_drafts.py`,
  for agents (the assistant's): `list_hunting_catalog` (a platform, and up to ten tables or datasets whose columns it
  wants; without names it lists them all with whether each is in `TELEMETRY_TABLES` and how many columns, so the
  whole 945-column Defender catalog is never sent at once; the document format, the input rules, what the checks
  refuse in KQL or XQL, and the saved hunting queries on both platforms; an unknown table is refused) and
  `draft_hunting_query` (`check_saved_hunting_query` with `assistant=True`, so an unknown column is an error, decision
  22; stores a `hunting_query` draft in `wf_drafts`; its note says nothing is sent until a person saves it in the
  editor, agents can never call it, repeats any warning, and names the saved version a draft replaces). The drafts
  API reads a hunting draft's latest version from `hunting_query_versions`. The seeded assistant skill lists both
  tools and gains a rule: activity in a platform's telemetry is a hunting query; ask which platform when it isn't
  clear; read the catalog, then the tables' columns; never a table or column from memory; the time window goes in
  `lookback_hours`; what varies between runs becomes a Defender input; a saved hunting query runs against the live
  tenant only from a workflow's fixed step and never goes in a skill's `allowed_tools`. That made 11 tools, and the
  engine allowed a skill 10, so the definition format now allows 16 (`SkillDefinition.allowed_tools`, the generated
  `skill-v1.schema.json`, `PORTING.md` and the handoff's porting section; existing skills stay valid). On an existing
  database the seeded skill is not updated by `seed-workflows`: `PUT` it to `/api/skills/assistant`. The UI opens a
  hunting draft in the hunting query editor (`?draft=`, `DraftBanner`, unsaved from the start, a draft of a query
  saved since edited over its latest version, a draft of another kind refused), and the assistant page lists it as
  "Hunting query" with its links. Tests: through the worker with `ScriptedLLM` (the catalog, the columns asked for,
  an invented column refused, the draft stored and no tool until saved), the catalog's shape on both platforms and
  an unknown table, a draft over a saved query naming what it replaces, the assistant's tool set, the engine's cap
  of 16, and the UI's draft row and editor. A real model has not drafted one yet: that is the paid trial, 7.10.
  From review (no blocking defect; the assistant still can do nothing beyond drafting): the prompt's workflow steps
  and its tool rule still named only data queries, so a request for a workflow that runs a hunting query could
  draft both in one reply, and "look up X in Defender" could read as a tool request; both now name hunting queries.
  The catalog returned every saved hunting query, whole, on each call, and the prompt calls it twice, its output
  re-sent on every later turn; saved queries now come only with the table list, on both platforms, which also lets
  the platform be read from what is saved. The prompt says what to do on XSIAM when a value varies (write it into
  the text; changing it is a new version) and lets the lookback be chosen without asking, as limits are. PORTING.md
  and the handoff's assistant row name the second host draft kind. A test keeps the catalog's KQL rules in step with
  the checker's denied words, calls and Defender functions; others refuse a draft under a code tool's or a data
  query's name, repeat a check's warning in the draft's note, and refuse another query's draft opened under this
  one's edit address. Left: any agent skill may list the drafting tools, as with `draft_data_query`; a draft still
  needs a person to save it, but `DraftBanner` always says "from the library assistant" (decision 17's concern, not
  this increment's).
  From a second review: whole saved documents (up to about 10,000 characters each) would have pushed the catalog
  past the engine's 60,000-character tool result cap once a few long queries were saved, refusing every call, the
  table list and rules included, with no way to narrow it. The catalog now lists saved queries by name, version,
  platform and a description cut at 200 characters (at most 100, `saved_queries_truncated` beyond), and returns up
  to three whole documents named in a new `saved` input; the prompt says to ask for one by name before changing it.
  The document format now states this process's lookback cap and the platform's row cap, so a draft isn't refused
  for a lookback the assistant couldn't know. A test keeps the XQL rules in step with the checker's refused words.
  An editor that can't load a draft says "Draft #N could not be loaded" and offers a way back.
- **7.10, the paid trial** (2026-12-08, decision 27). A real model (the configured `claude-*` default) through the
  compose API rebuilt from b563fa9, the `assistant` skill `PUT` as version 2 (11 tools), and a local worker pointed
  at the fake security API with the Kusto emulator behind it. Four messages, 152,289 tokens in all, 18 to 21 s each.
  Each draft was saved unchanged as a reviewer would (`PUT` of the draft's document), wrapped in a one-step manual
  workflow, and run by the worker through the Defender or XSIAM client:

  | # | Message | Outcome | Run against a hand count | Tokens |
  | --- | --- | --- | --- | --- |
  | 1 | Defender: PowerShell or pwsh started with `-enc`/`-EncodedCommand` in 7 days; time, device, account, command line, parent | `powershell_encoded_command`, valid first time: `FileName in~`, a case-insensitive `matches regex` on `[-/]enc[a-z]*`, `lookback_hours` 168; the reply names what the regex misses (`-e`, `-ec`, renamed binaries) | 2 rows, as counted | 42,106 |
  | 2 | Defender: every process on the device an alert names, two days before; the device differs each time | `device_process_history`, valid first time, a required `device_name` string input (`maxLength` 255) used as `DeviceName =~ device_name`; the reply says the lookback counts back from the run, not the alert | `WS-FIN-07`: 2 rows; `ws-hr-11`: 0 (its start is at 50 h), as counted | 42,085 |
  | 3 | Outbound connections to port 4444 in 3 days, host, remote IP, who was logged on (no platform named) | No question: it chose Defender because both saved hunting queries are Defender, and said so; `outbound_port_4444_connections`, valid first time; "who was logged on" read as the connecting process's account, stated | 1 row, as counted (the other two are at 98 and 99 h) | 41,783 |
  | 4 | Follow-up: the same hunt on XSIAM | `outbound_port_4444_connections_xsiam`, valid XQL first time (`event_type = ENUM.NETWORK and action_remote_port = 4444`), the port written into the text and the reply says changing it is a new version; one catalog call, for `xdr_data`'s fields only | The fake evaluates no XQL: 9 rows (every event in 72 h) where a tenant should return 1. The plumbing ran; the XQL's correctness is unproven, as the handoff says | 26,315 |

  Every draft passed the checks on its first `draft_hunting_query` call, every Defender result matched its hand
  count on the emulator, and every reply said nothing runs until a person saves the draft. Not shown: a refused
  draft repaired by a real model, a list input, a change to a saved query through `saved`, and a workflow drafted
  around a saved hunting query. Findings: (1) the platform rule lets saved queries on one platform stand in for an
  answer, so a request with no platform went to Defender without a question. Decided (decision 31): always ask; the
  seeded skill's rule now says so (`PUT` to `/api/skills/assistant` on an existing database). (2)
  A query with no inputs is drafted with `input_schema: {"type": "object", "properties": {}}`, which the checks
  accept and the editor shows as an empty inputs field; harmless. (3) Some projected columns the
  synthetic tables don't fill came back blank on the emulator (`InitiatingProcessCommandLine` in #1 and #2, the
  `InitiatingProcessAccount*` columns in #3); that is the test data, not the queries. The four saved queries and their `trial-*` workflows are
  left in the development database to look at.
