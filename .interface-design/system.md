# Interface patterns

Patterns adopted for more than one screen. Tokens and components live in `ui/src/index.css`.

- **Stage strip** (`ui/src/ArticleReader.tsx`, `.stage-strip`): the pipeline's stages as `aria-current` links above
  per-stage views, each showing its outcome as text (score, count, Not run, Failed). State is never shown by colour
  alone. The view lives in the URL (`?view=`).
- **Review by article** (`ui/src/ReviewPage.tsx`, `.queue-row`): a compact row per article (score badge, title and
  source, relevance, rule counts with the selected status bold). Rows open the article on its Rules view; reviewing
  happens there with `ReviewItem`, the same component the by-rule list uses.
- **Verdict badge** (`ui/src/badges.tsx` `VerdictBadge`, `.verdict-badge`): a coverage verdict as words, with a glyph
  (●, ◐, ○; none for Not assessed) and colour as second cues. Covered uses the `tag-user` tokens, Partly covered the
  amber `--partial` tokens, Not covered the danger tokens, Not assessed a dashed outline.
- **Run page** (`ui/src/workflows/CoverageRunPage.tsx`): a workflow run at `/workflow-runs/:id`. A back link to the
  Runs list when opened from it (with its filters), otherwise to its subject, a meta line (workflow version, run, status in words, duration, tokens of budget, "Re-run of #N"), worker
  banners shared with detection runs (`WorkerBanners`), one outcome banner with the next action (Retry failed steps,
  Resume), then the result. The steps list (`RunSteps.tsx`) opens expanded while there is no result, and folded
  after.
- **Gap-first grouped list** (`.verdict-group`, `.behaviour-row`): items grouped by verdict, gaps first (Not covered,
  Partly covered, Not assessed, Covered), with counts in the group headings and in a tally whose counts link to the
  groups. Rows keep source order inside a group; Details opens the evidence.
- **Coverage line** (`ui/src/workflows/CoverageLine.tsx`, `.coverage-line`): one quiet row on the article page with
  the latest check's counts or progress, Open, and Check again. Check again is hidden while a check runs.
- **Execution spine with insertion slots** (`ui/src/workflows/WorkflowGraph.tsx` `editing`, `graph.ts` slots,
  `canvasEdit.ts` `places`): when order is execution, the column is the only layout; slots (real buttons, quiet until
  the column is hovered or focused) are the only place to add or drop, and every slot is also reachable by name from
  a Move to select and by Alt+Up and Alt+Down.
- **Source picker** (`ui/src/workflows/StepInspector.tsx` `SourcePicker`): one fieldset per input, named by the
  input, with its requirement and type; Source (grouped: run input, this item, earlier steps, a fixed value, as
  text), Field with each output field's type, the resulting value shown as code, and messages under it as
  "Problem:" (the API) or "Check:" (the browser's own wiring checks).
- **Explanation beside the source** (`ui/src/workflows/DataQueryEditor.tsx`, `QueryExplanation.tsx`,
  `.has-explanation`, `.query-approval`): for a document a model may have written, the platform's plain-language
  account (from a validate route, never re-derived in the UI) sits in a column beside the JSON from 1000px, first
  above it when narrower. It is re-checked after typing stops and is only shown for the text it was written from
  ("Checking…" otherwise). Facts come in a fixed order in a `.draft-approval-facts` list; risk is tagged in words
  ("Untrusted…", "Relative to profile…"), never colour alone. Live problems never move focus; a refused save does.
- **Form editor for a document that holds code** (`ui/src/workflows/HuntingQueryEditor.tsx`): when one field is a
  program (a hunting query's KQL or XQL), edit it as a real multi-line code field (`wrap="off"`, a character count),
  not as a JSON string; scalars are native inputs, and a nested schema stays a small JSON field whose errors are
  placed on a line (`jsonLocate.ts`). Errors route to their field by the first segment of the path, as "Problem: …"
  under it, only after a refused save (live problems stay in the explanation column, so the fields never move
  while typing). Keys the form has no field for are kept and sent, so the server names them. The explanation
  column is unchanged from "Explanation beside the source"; text it repeats from the form is folded in a
  `<details>`.
- **Output by shape** (`ui/src/workflows/OutputView.tsx`): any workflow output, read like a briefing. An object is
  a section per key in its own order (humanised headings, known acronyms kept, list headings with their count);
  consecutive short values gather into one `.draft-approval-facts` list; long strings are prose (`70ch`, wrapping,
  clipped past 2,000 characters); short-string lists and ATT&CK ids are chips; arrays of flat objects are tables
  with copyable rows; an empty list says "None". Everything is a text node: article and model text never becomes
  HTML or a link. A Formatted/JSON toggle (JSON wraps, `.code-block-wrap`); the result is only ever the workflow's
  last step, or, when its `when` skipped that one, the last step that ran (the caption names the skipped step).
- **Step row** (`ui/src/workflows/RunSteps.tsx`, `.run-steps`): name and what it ran, status in words, facts; then, as
  closed `<details>` in this order, Show input, Show tool calls (N), Show items (N), Show output. Content is rendered and
  fetched only while open. A skipped step has no input and says why in a sentence instead, fetched with its row.
  The panel is one `<details>` headed Steps: open at first while there is no result, then as the person leaves it. A loop's items are one line
  each (number, the item compactly, status) and open to the same rows.
- **Run on the canvas** (`ui/src/workflows/DefinitionEditor.tsx`, `CanvasRun.tsx`, `runMarks.ts`, `.canvas-run`): Run
  beside Save, labelled with the version it runs ("Run v3", "Save as v4 and run"); the run input is checked before
  anything is saved. A save that switches a trigger on or changes it asks inline first (`.save-confirm`,
  `role="alertdialog"`, the words from `TriggerChange`; Not now returns focus). Node marks say each step's status in
  words (Running, Done, Done with errors, Failed, Skipped, Not run; loops with item counts), the tone a second cue;
  results from another version stay muted with "· vN" under a stale banner. The Runs choice beside the canvas shows
  the run line, the selected node's step row with input and output open, and the run input. The run page stays the
  record.
- **Decision on a run** (`ui/src/workflows/DecisionPanel.tsx`, `decisions.ts`, `.run-decision`): a review request filed
  by a workflow's last step takes the Result's place: a status line in words ("Decision waiting" in accent with "Decide ↓",
  or "Approved by local · date", focused after deciding), the title as `h2`, the question as the focus, the note under it
  once decided, the evidence through `OutputView` under its untrusted caption, and while it waits the form last (Note
  (optional), Approve, Reject, a sentence saying the decision is final). The run keeps its status word ("Finished") and
  appends the decision; the Runs list shows it as a second line in the Status cell and filters by Decision; the Runs nav
  item counts waiting decisions. Nothing says the run is paused.
- **Switched side column** (`ui/src/workflows/WorkflowCanvas.tsx`, `.side-switch`, wraps): beside the canvas, one column with
  pressed-button choices (Details, Components, Assistant, Runs) rather than a third column; a hidden choice says what it is
  doing ("Assistant · replying"). Choosing an insertion slot opens Components on that slot.
- **Node kinds** (`ui/src/workflows/graph.ts`, `WorkflowGraph.tsx`, `.step-frame`, `.step-node-*`): each card says its kind
  as a word (Trigger, Tool, Skill, Agent, Loop, Approval) and has one of three tones: tools, the trigger and loops plain,
  skills and agents blue (`--tag-seed-*`), an approval amber (`--partial*`); never a hue per kind. A tool that reads the
  tenant, sends outside or writes a draft repeats that under its name. The trigger is always the first node (title,
  what starts a run, the run input one a line) and selecting it shows its settings. A `when` is a pill above its card
  (`.step-gate`) where the edge lands; dashed borders mean Skipped only.
- **Components** (`WorkflowCanvas.tsx` `Components`): what a step can run, filtered: New skill, then tools grouped by
  what they touch (an `h4` per group), Agents, Skills, Approval, Loop (top level only), and the library assistant's own
  tools in a closed `<details>` that a matching filter opens. It adds at a chosen +, else after the selected step (the
  trigger: first), else at the end, and says where ("Adds after extract."); a chosen + offers "Use the selected step".
- **What a tool touches** (`ui/src/workflows/access.ts`): one label and one sentence per access kind, used by the cards,
  Components, the inspector ("{label}. {sentence}" with About this tool, opening in a new tab from the editor), the
  library's Agents (widest reach) and Tools tables, and the tool page (`ToolPage.tsx`, `.tool-facts`).
- **Proposed change on the canvas** (`ui/src/workflows/AssistantPanel.tsx`, `.proposal`): a model's change states its own
  status ("Not applied", "On the canvas, not saved"), summarises by step, warns first when it would start runs, and
  previews read-only with a word on each step and a bar saying it isn't applied. Apply is one undoable edit.
- **Schema as fields** (`ui/src/workflows/SchemaEditor.tsx`, `.schema-field`): a JSON Schema object as one fieldset per field
  (name, type, required, what it is), nested objects beneath, two levels deep; deeper ones are read-only with "edit as
  JSON". Names apply on blur or Enter, so a half-typed name never collides.
- **What changed** (`ui/src/workflows/DocumentChanges.tsx`, `diff.ts`): two versions of a library document as lines
  with + and −, as `ins` and `del` and with colour as a second cue; unchanged runs fold to a count. In an editor it is
  a `<details>` whose summary carries the counts, open when the edit is an assistant draft. In History each version
  opens its changes under its row.
- **Runs list** (`ui/src/workflows/RunsPage.tsx`, the Runs tab): run, workflow name, subject (the article's number
  and title, else the inputs), status in words, queued, took; filters (workflow, status group) in the URL; the
  assistant's own runs only when chosen; polls while any run is active and says when queued runs have no worker.
  A run opened from it goes back to it with its filters.
- **Proposal card** (`ui/src/workflows/RunProposal.tsx`): a proposed run states its own status ("Proposed run ·
  Not started"), shows the article by number and title so a wrong id is caught before spending, and starts only
  on "Start run"; once started it follows the run in words and links to the result when it finishes.

