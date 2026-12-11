import { lazy, Suspense, useEffect, useRef, useState } from 'react'

import {
  ApiError,
  checkWorkflow,
  describeError,
  getDefinition,
  getDraft,
  listDefinitions,
  listDefinitionVersions,
  listRunDrafts,
  listTools,
  saveDefinition,
  startWorkflowRun,
  type DefinitionKind,
  type Draft,
  type ToolInfo,
} from '../api'
import { definitionHref, setLeaveGuard } from '../routes'
import { EditChanges } from './DocumentChanges'
import { DraftApproval } from './DraftApproval'
import { DraftBanner, SaveSkillsFirst } from './DraftBanner'
import { unsavedSkillDrafts } from './drafts'
import { GraphBoundary } from './GraphBoundary'
import { allSteps, canvasCanEdit, describePath, splitError, splitStepPath, stepPath, type Notice, type SkillDoc, type WorkflowDoc } from './definitions'
import { lineColumn, locate, scanJson, selectLine } from './jsonLocate'
import { AssistantPanel } from './AssistantPanel'
import { CanvasRun } from './CanvasRun'
import { TriggerChange } from './DraftApproval'
import { runMarks, runNote } from './runMarks'
import { runErrors, runInput, runValues as typedValues, type RunValues } from './runInput'
import { armsTrigger } from './triggers'
import { useRunVersion } from './useRunVersion'
import { useWorkflowRun } from './useWorkflowRun'
import { changesTo, marksOf, parseWorkflow } from './proposal'
import { uniqueId, insertStep } from './canvasEdit'
import { BLANK_SKILL, isSkillDirty, slugFrom, type SkillEdit, type SkillProblem } from './skillEdit'
import { SkillForm } from './SkillForm'
import { storeEntries, useAssistant } from './useAssistant'
import { WorkflowCanvas, type CanvasProblem, type CanvasSide } from './WorkflowCanvas'
import { TRIGGER_NODE } from './graph'

const WorkflowGraph = lazy(() => import('./WorkflowGraph'))

const TEMPLATES: Record<DefinitionKind, Record<string, unknown>> = {
  // A blank canvas: built by hand from its one + slot, or by asking the assistant, which a new workflow opens on.
  workflow: { slug: '', name: '', description: '', inputs: [], limits: { token_budget: 100000 }, steps: [] },
  skill: {
    slug: 'new-skill',
    name: 'New skill',
    description: '',
    model_tier: 'fast',
    limits: { max_output_tokens: 2000 },
    input_schema: { type: 'object', required: ['text'], properties: { text: { type: 'string' } } },
    output_schema: { type: 'object', required: ['summary'], properties: { summary: { type: 'string' } } },
    instructions: 'Say what the model should do with its input, and what to return.',
  },
}

interface Problem {
  path: string | null
  message: string
  offset?: number // a syntax error's position, which has no path
  // A workflow's problems are also keyed to their step, so they stay on it when the canvas moves steps (`step` null:
  // the workflow's own fields). The index path is re-derived from the step when the problem is located.
  step?: string | null
  rest?: string
}

export type EditorView = 'canvas' | 'json'

/** The current error path of a problem: a step's problems follow the step to wherever it is now. */
function currentPath(document: WorkflowDoc, problem: Problem): string | null {
  if (!problem.step || problem.rest === undefined) return problem.path
  const at = stepPath(document, problem.step)
  return at === null ? null : [at, problem.rest].filter(Boolean).join('.') // a removed step's problems point nowhere
}

/** The editor's own URL with another view: `draft` and `from` stay, so a new tab opens the same edit's base. */
function viewHref(view: EditorView): string {
  const query = new URLSearchParams(window.location.search)
  if (view === 'canvas') query.delete('view')
  else query.set('view', view)
  const search = query.toString()
  return `${window.location.pathname}${search ? `?${search}` : ''}`
}

function isTyping(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && (['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName) || target.isContentEditable)
}

/** A skill's instructions are edited in their own box, not in the JSON: problems with them point there. */
function isInstructions(kind: DefinitionKind, path: string | null): boolean {
  return kind === 'skill' && path !== null && path.split('.')[0] === 'instructions'
}

/** The graph preview takes any object; a document whose fields have the wrong types is caught by GraphBoundary. */
/** A carried edit's preview, if it parses. */
function previewOf(text: string | null): WorkflowDoc | null {
  if (text === null) return null
  try {
    return asPreview(text)
  } catch {
    return null
  }
}

function asPreview(text: string): WorkflowDoc | null {
  const parsed: unknown = JSON.parse(text)
  return typeof parsed === 'object' && parsed !== null && !Array.isArray(parsed) ? (parsed as WorkflowDoc) : null
}

interface Loaded {
  text: string
  instructions: string // skills only: edited as prose, put back on save
  from: number | null // the version the edit started from
  latest: number | null // the latest version when the editor opened
  latestDocument: Record<string, unknown> | null // what saving replaces
  draft: Draft | null // `?draft=`: the assistant's draft is in the text, not yet saved
  skillDrafts: Draft[] // a workflow draft's skills drafted with it in its run and not saved yet
}

function split(kind: DefinitionKind, document: Record<string, unknown>): { text: string; instructions: string } {
  if (kind === 'skill') {
    const { instructions, ...rest } = document
    return { text: JSON.stringify(rest, null, 2), instructions: typeof instructions === 'string' ? instructions : '' }
  }
  return { text: JSON.stringify(document, null, 2), instructions: '' }
}

/** `split` undone: the document as it is saved. */
function whole(kind: DefinitionKind, rest: Record<string, unknown>, instructions: string): Record<string, unknown> {
  return kind === 'skill' ? { ...rest, instructions } : rest
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/**
 * The definition editor (`/library/{kind}s/:slug/edit[?from=N]`, `/library/new/{kind}`): the JSON in a text area
 * (skill instructions in their own), problems listed above it with the line each one is on. Saving always makes the
 * next version, whichever version the edit started from; an identical document saves nothing.
 *
 * `?draft=ID` opens an assistant draft: the latest version (or the template) stays the base and the draft is the
 * unsaved edit, so Save is the only way it becomes a version and leaving asks first.
 */
async function loadBase(kind: DefinitionKind, slug: string | null, from: number | null): Promise<Loaded> {
  if (!slug) return { ...split(kind, TEMPLATES[kind]), from: null, latest: null, latestDocument: null, draft: null, skillDrafts: [] }
  const [found, versions, newest] = await Promise.all([
    getDefinition(kind, slug, from ?? undefined),
    listDefinitionVersions(kind, slug),
    from === null ? null : getDefinition(kind, slug),
  ])
  return {
    ...split(kind, found.document),
    from: found.version,
    latest: versions[0]?.version ?? found.version,
    latestDocument: (newest ?? found).document,
    draft: null,
    skillDrafts: [],
  }
}

async function loadDraft(kind: DefinitionKind, slug: string | null, id: number): Promise<Loaded> {
  const draft = await getDraft(id)
  if (draft.kind !== kind || (slug !== null && draft.slug !== slug)) {
    throw new Error(`draft #${id} is the ${draft.kind} '${draft.slug}', not this one.`)
  }
  const [base, runDrafts] = await Promise.all([
    loadBase(kind, slug, null),
    // Only for the notice to save its skills first; without it, saving still refuses a workflow whose skill isn't saved.
    kind === 'workflow' && draft.run_id !== null ? listRunDrafts(draft.run_id).catch(() => []) : Promise.resolve([]),
  ])
  return { ...base, draft, skillDrafts: unsavedSkillDrafts(draft, runDrafts) }
}
export function DefinitionEditor({
  kind,
  slug,
  from,
  draft = null,
  view = 'canvas',
  onViewChange = () => {},
  onSaved,
  onCancel,
  onRedirect = onCancel,
  onReplace = onSaved,
  run = null,
  onRunChange = () => {},
  notice = null,
  carried = null,
  pollMs,
}: {
  kind: DefinitionKind
  slug: string | null // null: a new definition, named by the slug in its document
  from: number | null
  draft?: number | null
  view?: EditorView // workflows: the canvas or the JSON text, one document either way
  onViewChange?: (view: EditorView) => void
  onSaved: (href: string, notice: Notice) => void
  onCancel: (href: string) => void
  onRedirect?: (href: string) => void // replaces this page in the history (a draft that belongs in another editor)
  // Workflows stay in the editor when saved. A first save (new, a draft, `?from=`) moves to the plain editor URL instead,
  // replacing this page, with the notice to show there and any edit made while it saved, kept unsaved over it.
  onReplace?: (href: string, notice: Notice, carried?: string) => void
  run?: number | null // `?run=`: the run started here, followed beside the canvas
  onRunChange?: (run: number) => void
  notice?: Notice | null // what the save that brought the editor here said
  carried?: string | null // the text edited while that save was sent: shown, unsaved, over the version it made
  pollMs?: number
}) {
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [text, setText] = useState('')
  const [instructions, setInstructions] = useState('')
  const [problems, setProblems] = useState<Problem[] | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [preview, setPreview] = useState<WorkflowDoc | null>(null)
  // Canvas edits, undoable: the text before each one, and the ones undone. Typing in the JSON clears both.
  const [past, setPast] = useState<string[]>([])
  const [future, setFuture] = useState<string[]>([])
  const [canvasNotice, setCanvasNotice] = useState<string | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [focusInspector, setFocusInspector] = useState(0)
  const pendingLine = useRef<number | null>(null) // a line to select once the JSON view is showing
  const [checking, setChecking] = useState(false)
  const [side, setSide] = useState<CanvasSide>(
    kind !== 'workflow' ? 'details' : slug === null && draft === null ? 'assistant' : run !== null ? 'runs' : 'details', // a followed run opens on Runs
  )
  // Running from the editor: the followed run, the run input typed beside the canvas, and a save that asks first.
  const followed = useWorkflowRun(kind === 'workflow' ? run : null, pollMs)
  const [runInputValues, setRunInputValues] = useState<RunValues>({})
  const [runFieldErrors, setRunFieldErrors] = useState<Record<string, string>>({})
  const [runFormErrors, setRunFormErrors] = useState<string[]>([])
  const [phase, setPhase] = useState<'saving' | 'starting' | null>(null)
  const [confirming, setConfirming] = useState<'save' | 'run' | null>(null)
  const [saveNotice, setSaveNotice] = useState<Notice | null>(notice)
  const [focusRuns, setFocusRuns] = useState<string | null>(null) // after Run: the Runs heading, or a field to correct
  const runsHeading = useRef<HTMLHeadingElement>(null)
  const runButton = useRef<HTMLButtonElement>(null)
  const saveButton = useRef<HTMLButtonElement>(null)
  const askedFrom = useRef<HTMLElement | null>(null) // the button whose press asked the trigger question
  const confirmButton = useRef<HTMLButtonElement>(null)
  const [previewed, setPreviewed] = useState<Draft | null>(null) // a proposed change shown on the canvas, not applied
  // The assistant's drafts applied here: the text each one made, which is in the undo history until it is undone; and
  // those whose place in that history typing in the JSON cleared.
  const [applied, setApplied] = useState<ReadonlyMap<number, string>>(new Map())
  const [settled, setSettled] = useState<ReadonlySet<number>>(new Set())
  const isApplied = (id: number) => settled.has(id) || (applied.has(id) && (text === applied.get(id) || past.includes(applied.get(id)!)))
  const anyApplied = [...applied.keys()].some(isApplied)
  // A skill written or changed beside the canvas. Its own save: the workflow stays an unsaved edit.
  const [skillEdit, setSkillEdit] = useState<SkillEdit | null>(null)
  const [skillShown, setSkillShown] = useState(false)
  const [skillProblems, setSkillProblems] = useState<SkillProblem[]>([])
  const [skillFailure, setSkillFailure] = useState<string | null>(null)
  const [savingSkill, setSavingSkill] = useState(false)
  const [catalogVersion, setCatalogVersion] = useState(0)
  const [tools, setTools] = useState<ToolInfo[] | null>(null) // the skill form's list, and what each tool touches in a workflow's preview
  const inspectorHeading = useRef<HTMLHeadingElement>(null)
  const textarea = useRef<HTMLTextAreaElement>(null)
  const prose = useRef<HTMLTextAreaElement>(null)
  const problemsHeading = useRef<HTMLHeadingElement>(null)
  const name = slug ?? `the new ${kind}`

  // The assistant's panel beside the canvas. Its state lives here: the canvas mounts afresh on a view switch.
  const assistantKey = (of: string) => `workflow-assistant/${of}`
  const untouched = slug === null && loaded !== null && text === loaded.text // the template nobody has edited yet
  const assistant = useAssistant({
    storageKey: kind === 'workflow' && slug !== null ? assistantKey(slug) : null,
    pollMs,
    enabled: side === 'assistant',
    onReply: (reply) => {
      setPreviewed(null) // what it showed may no longer be the newest proposal
      setCanvasNotice(reply.reply ? 'The assistant replied.' : 'The assistant gave no reply.') // said without moving focus
    },
    editing: () => {
      setCanvasNotice(null)
      setPreviewed(null)
      if (untouched) return { base: text, sent: undefined } // it would be asked to keep the template
      const shown = parseWorkflow(text) ?? {}
      const now = (problems ?? []).flatMap((problem) => {
        const path = currentPath(shown, problem) // where its step is now
        return path === null && problem.step ? [] : [`${path ?? 'document'}: ${problem.message}`.slice(0, 500)]
      })
      const exists = selected !== null && allSteps(shown).some((step) => step.id === selected)
      return { base: text, sent: { document: text, ...(exists && { selected_step: selected }), problems: now.slice(0, 20) } }
    },
  })

  const carriedText = useRef(carried) // read once, when the version loads

  // The latest callback, without reloading the definition when the parent re-renders.
  const redirect = useRef(onRedirect)
  useEffect(() => {
    redirect.current = onRedirect
  })

  useEffect(() => {
    let current = true
    const load = draft !== null ? loadDraft(kind, slug, draft) : loadBase(kind, slug, from)
    load
      .then((result) => {
        if (!current) return
        if (result.draft && slug === null && result.draft.latest_version !== null) {
          // Saved since the assistant drafted it (a new skill saved first, say): edit it over that version instead.
          redirect.current(`${definitionHref(kind, result.draft.slug)}/edit?draft=${result.draft.id}`)
          return
        }
        setLoaded(result)
        const shown = result.draft ? split(kind, result.draft.document) : result
        setText(carriedText.current ?? shown.text)
        if (kind === 'workflow') setPreview(previewOf(carriedText.current) ?? asPreview(shown.text)) // a saved document or draft always parses
        setInstructions(shown.instructions)
      })
      .catch((error) => current && setLoadError(error instanceof Error && !(error instanceof ApiError) ? error.message : describeError(error)))
    return () => {
      current = false
    }
  }, [kind, slug, from, draft])

  const dirty = loaded !== null && (text !== loaded.text || instructions !== loaded.instructions)
  const fromOlder = loaded !== null && loaded.from !== null && loaded.latest !== null && loaded.from !== loaded.latest
  // Run saves first unless the canvas is exactly a saved version, the latest one.
  const needsSave = loaded !== null && (slug === null || draft !== null || dirty || fromOlder)
  const runVersion = useRunVersion(kind === 'workflow' ? slug : null, followed.run)

  // After Run, focus goes to what needs the person: the Runs heading, or the first run input to correct.
  useEffect(() => {
    if (side !== 'runs' || focusRuns === null) return
    if (focusRuns === 'heading') runsHeading.current?.focus()
    else globalThis.document.getElementById(focusRuns)?.focus()
    setFocusRuns(null)
  }, [side, focusRuns])
  useEffect(() => {
    if (confirming) confirmButton.current?.focus()
  }, [confirming])
  // The followed run's input fills the run input once, so another run changes only what differs.
  const followedId = followed.run?.id
  const prefilled = useRef<number | null>(null)
  const hasLoaded = loaded !== null
  useEffect(() => {
    if (!followed.run || followedId === undefined || !hasLoaded || prefilled.current === followedId) return
    prefilled.current = followedId
    const inputs = parseWorkflow(text)?.inputs
    const input = followed.run.input
    if (Array.isArray(inputs)) setRunInputValues((typed) => (Object.keys(typed).length > 0 ? typed : typedValues(inputs, input)))
    // once per followed run, as soon as the definition has loaded
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [followedId, hasLoaded])

  // The skill form on a skill's own page lists the tools it may allow; a workflow's JSON preview says what each touches.
  useEffect(() => {
    let current = true
    listTools()
      .then((found) => current && setTools(found))
      .catch(() => {}) // the form says the list isn't loaded; the JSON still edits it
    return () => {
      current = false
    }
  }, [kind])

  // Ask before leaving an unsaved edit: in-app links through the leave guard, closing the tab through the browser.
  const skillDirty = isSkillDirty(skillEdit)
  const skillName = skillEdit?.document.slug || 'without a name'
  useEffect(() => {
    if (!dirty && !skillDirty) return
    const question =
      draft !== null
        ? `Leave without saving draft #${draft}?`
        : dirty
          ? `Discard your unsaved edit of ${name}${skillDirty ? ` and the skill ${skillName}` : ''}?`
          : `Discard your unsaved skill ${skillName}?`
    setLeaveGuard(() => window.confirm(question))
    const onUnload = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', onUnload)
    return () => {
      setLeaveGuard(null)
      window.removeEventListener('beforeunload', onUnload)
    }
  }, [dirty, skillDirty, skillName, name, draft])

  // The graph preview follows the last text that parsed. Typing here ends the canvas's undo history: undoing a canvas
  // edit would otherwise drop what was typed after it.
  function edit(next: string) {
    setSettled(new Set([...settled, ...[...applied.keys()].filter(isApplied)]))
    setText(next)
    setPast([])
    setFuture([])
    setCanvasNotice(null)
    setSaveNotice(null)
    setConfirming(null)
    show(next)
  }

  function show(next: string) {
    if (kind !== 'workflow') return
    try {
      const parsed = asPreview(next)
      if (parsed) setPreview(parsed)
    } catch {
      // keep the last good one
    }
  }

  /** A canvas edit: the new document becomes the text (formatted), undoably; `select` changes the selected step. */
  function applyCanvas(next: WorkflowDoc, message: string, select?: string | null, renamed?: { from: string; to: string }) {
    const nextText = JSON.stringify(next, null, 2)
    setPreviewed(null)
    if (nextText !== text) {
      setPast((earlier) => [...earlier.slice(-99), text])
      setFuture([])
      setText(nextText)
      show(nextText)
      setSaveNotice(null)
      setConfirming(null)
    }
    setCanvasNotice(message)
    if (renamed) setProblems((shown) => shown && shown.map((problem) => (problem.step === renamed.from ? { ...problem, step: renamed.to } : problem)))
    if (select !== undefined) {
      // Focus goes to what replaces the control just used: the new step's inspector, or the settings after a delete.
      setSelected(select)
      setFocusInspector((n) => n + 1)
    }
  }

  /** The assistant's proposal in place of the workflow, as one edit to undo, then checked as saving would. */
  function applyProposal(draft: Draft) {
    const next = draft.document as WorkflowDoc
    const nextText = JSON.stringify(next, null, 2)
    applyCanvas(next, 'Applied the proposed change. Undo takes it back.')
    setApplied((before) => new Map(before).set(draft.id, nextText))
    if (selected !== null && !allSteps(next).some((step) => step.id === selected)) setSelected(null)
    void check(nextText, 'Applied the proposed change. No problems; not saved yet.')
  }

  // The canvas as it is when a request comes back, not as it was when it was sent.
  const live = useRef({ text, applyCanvas })
  useEffect(() => {
    live.current = { text, applyCanvas }
  })

  /** Open a skill in the form beside the canvas, in place of any other being edited there. */
  function showSkill(next: SkillEdit) {
    if (skillDirty && !window.confirm(`Discard your unsaved skill ${skillName}?`)) return
    setSkillEdit(next)
    setSkillProblems([])
    setSkillFailure(null)
    setSide('details')
    setSkillShown(true)
  }

  function closeSkill() {
    if (skillDirty && !window.confirm(`Discard your unsaved skill ${skillName}?`)) return
    setSkillEdit(null)
    setSkillShown(false)
    setFocusInspector((n) => n + 1)
  }

  /** A saved skill's latest version, or an assistant's change to it, with who else uses it. */
  async function openSkill(slug: string, target: SkillEdit['target'], proposed?: Draft) {
    try {
      const [found, all] = await Promise.all([getDefinition('skill', slug), listDefinitions('skill')])
      const document = found.document as SkillDoc
      showSkill({
        document: proposed ? (proposed.document as SkillDoc) : document,
        saved: { document, version: found.version },
        usedBy: all.find((skill) => skill.slug === slug)?.used_by ?? [],
        target,
        wires: {},
        fromAssistant: proposed !== undefined,
      })
    } catch (error) {
      setCanvasNotice(`Could not open the skill ${slug}: ${describeError(error)}`)
    }
  }

  function reviewSkill(proposed: Draft) {
    if (proposed.latest_version !== null) void openSkill(proposed.slug, null, proposed)
    else showSkill({ document: proposed.document as SkillDoc, saved: null, usedBy: [], target: null, wires: {}, fromAssistant: true })
  }

  async function saveSkill() {
    if (!skillEdit) return
    const { document, saved } = skillEdit
    const target = document.slug ?? ''
    setSkillFailure(null)
    setSkillProblems([])
    if (!target) {
      setSkillProblems([{ path: document.name ? 'slug' : 'name', message: 'Give the skill a name.' }])
      return
    }
    setSavingSkill(true)
    try {
      if (!saved) {
        const taken = await getDefinition('skill', target).then(
          () => true,
          (error) => (error instanceof ApiError && error.status === 404 ? false : Promise.reject(error)),
        )
        if (taken) {
          setSkillProblems([{ path: 'slug', message: `'${target}' already exists: choose another slug, or add that skill's step and edit it.` }])
          return
        }
      }
      const result = await saveDefinition('skill', target, document as Record<string, unknown>)
      placeSkill(skillEdit, result.saved.version)
      setSkillEdit(null)
      setSkillShown(false)
      setCatalogVersion((n) => n + 1)
      assistant.refreshDrafts()
    } catch (error) {
      if (error instanceof ApiError && error.status === 422) setSkillProblems(error.errors.map(splitError))
      else setSkillFailure(`Could not save the skill: ${describeError(error)} It is still here.`)
    } finally {
      setSavingSkill(false)
    }
  }

  /** The saved skill on the canvas: its new step, or the step it was opened from, wired to what its fields were taken
   * from. A skill that calls tools runs in an agent step and any other in a skill step, so its steps change with it. */
  function placeSkill({ document: skill, target, wires }: SkillEdit, version: number) {
    const slug = skill.slug!
    const said = `Saved the skill ${slug}, version ${version}`
    const type = skill.allowed_tools?.length ? ('agent' as const) : ('skill' as const)
    const input = Object.fromEntries(Object.entries(wires).filter(([field]) => Object.hasOwn(skill.input_schema?.properties ?? {}, field)))
    const now = parseWorkflow(live.current.text)
    if (!now || !canvasCanEdit(now)) return setCanvasNotice(`${said}.`)
    if (target && 'place' in target) {
      const id = uniqueId(now, slug)
      try {
        live.current.applyCanvas(insertStep(now, { id, type, skill: slug, input }, target.place), `${said}, and added ${id}.`, id)
      } catch {
        setCanvasNotice(`${said}. Its place is gone: add its step with a + on the canvas.`)
      }
      return
    }
    const next = structuredClone(now)
    for (const step of allSteps(next)) {
      if (step.skill !== slug) continue
      step.type = type
      if (target && step.id === target.step) step.input = { ...step.input, ...input }
    }
    live.current.applyCanvas(next, `${said}.`, target ? target.step : undefined)
  }

  /** Switch view. The canvas mounts afresh each time, so a pending focus request is dropped when it is left. */
  function switchView(next: EditorView) {
    if (next === 'json') setFocusInspector(0)
    onViewChange(next)
  }

  function undo() {
    const previous = past.at(-1)
    if (previous === undefined) return
    setPast(past.slice(0, -1))
    setFuture([text, ...future])
    setText(previous)
    show(previous)
    setPreviewed(null)
    setConfirming(null)
    setCanvasNotice('Undone.')
  }

  function redo() {
    const next = future[0]
    if (next === undefined) return
    setFuture(future.slice(1))
    setPast([...past, text])
    setText(next)
    show(next)
    setPreviewed(null)
    setConfirming(null)
    setCanvasNotice('Redone.')
  }

  // Ctrl+Z and Ctrl+Shift+Z anywhere on the page while the canvas shows (outside text fields, which undo their own
  // typing): pressing Undo until it is disabled leaves focus on the page, and Redo must still work from there.
  const history = useRef({ undo, redo })
  useEffect(() => {
    history.current = { undo, redo }
  })
  const canvasShown = kind === 'workflow' && view === 'canvas'
  useEffect(() => {
    if (!canvasShown) return
    const onKey = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'z' || isTyping(event.target)) return
      event.preventDefault()
      if (event.shiftKey) history.current.redo()
      else history.current.undo()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [canvasShown])

  function selectStep(id: string | null) {
    setSelected(id)
    setSkillShown(false) // an unsaved skill stays a click away
    if (id !== null) setFocusInspector((n) => n + 1)
  }

  // A line link from the canvas opens the JSON view first; the line is selected once the text area is there.
  useEffect(() => {
    if (view === 'json' && pendingLine.current !== null && textarea.current) {
      selectLine(textarea.current, pendingLine.current)
      pendingLine.current = null
    }
  }, [view])

  function showLine(offset: number) {
    if (view !== 'json') {
      pendingLine.current = offset
      switchView('json')
    } else {
      goToLine(offset)
    }
  }

  useEffect(() => {
    if (problems && problems.length > 0) problemsHeading.current?.focus()
  }, [problems])

  function goToLine(offset: number) {
    if (textarea.current) selectLine(textarea.current, offset)
  }

  function format() {
    try {
      edit(JSON.stringify(JSON.parse(text), null, 2))
    } catch {
      // nothing to format until it parses; Save explains why
    }
  }

  /**
   * What Save and Check send: the document and the slug it goes to, or null with the problems shown (text that isn't
   * a JSON object, no slug, or a new definition whose slug is taken).
   */
  async function prepare(source = text): Promise<{ document: Record<string, unknown>; target: string } | null> {
    const scan = scanJson(source)
    if (scan.error) {
      setProblems([{ path: null, message: `Not valid JSON: ${scan.error.message}.`, offset: scan.error.offset }])
      return null
    }
    const parsed: unknown = JSON.parse(source)
    if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
      setProblems([{ path: null, message: 'The document must be a JSON object ({ … }).' }])
      return null
    }
    const document: Record<string, unknown> = { ...(parsed as Record<string, unknown>), ...(kind === 'skill' ? { instructions } : {}) }
    const target = slug ?? (typeof document.slug === 'string' ? document.slug : '')
    if (!target) {
      setProblems([{ path: 'slug', message: 'Give the new definition a slug.', ...(kind === 'workflow' ? { step: null, rest: 'slug' } : {}) }])
      setSide('details') // the workflow's settings, where the slug is set
      return null
    }
    if (!slug) {
      const taken = await getDefinition(kind, target).then(
        () => true,
        (error) => (error instanceof ApiError && error.status === 404 ? false : Promise.reject(error)),
      )
      if (taken) {
        setProblems([{ path: 'slug', message: `'${target}' already exists: open it to edit it, or choose another slug.`, ...(kind === 'workflow' ? { step: null, rest: 'slug' } : {}) }])
        return null
      }
    }
    return { document, target }
  }

  // A workflow saved over its own editor URL stays here; a first save moves to that URL, in the same view.
  const inPlace = kind === 'workflow' && slug !== null && draft === null && from === null
  const editorHref = (target: string, runId?: number) => {
    const query = new URLSearchParams()
    if (runId !== undefined) query.set('run', String(runId)) // the run is followed on the canvas
    else if (view === 'json') query.set('view', 'json')
    return `${definitionHref('workflow', target)}/edit${query.size > 0 ? `?${query}` : ''}`
  }

  /** Save the text as it is now as the next version. Null when it was refused (the problems are shown) or failed. */
  async function saveVersion(): Promise<{ target: string; version: number; notice: Notice; source: string } | null> {
    const source = text
    const sourceInstructions = instructions
    const prepared = await prepare(source)
    if (!prepared) return null
    const { document, target } = prepared
    try {
      const { saved, created } = await saveDefinition(kind, target, document)
      const intervening =
        created && loaded?.latest != null && saved.version > loaded.latest + 1
          ? ` Version ${loaded.latest + 1} was saved by someone else after you opened version ${loaded.from}; yours is the newest.`
          : ''
      // The conversation goes on over the saved version: under its name, now it has one, and knowing what was applied.
      if (kind === 'workflow' && assistant.entries.length > 0) {
        storeEntries(
          assistantKey(target),
          assistant.entries.map((entry) => {
            const taken = entry.role === 'assistant' ? entry.drafts.filter((found) => isApplied(found.id)).map((found) => found.id) : []
            return entry.role === 'assistant' && taken.length > 0 ? { ...entry, applied: [...(entry.applied ?? []), ...taken] } : entry
          }),
        )
      }
      setProblems(null)
      if (inPlace) {
        // The text that was sent is the new base: an edit made while it was saving stays unsaved.
        setLoaded((before) =>
          before && {
            ...before,
            text: source,
            instructions: sourceInstructions,
            from: saved.version,
            latest: Math.max(before.latest ?? 0, saved.version),
            latestDocument: document,
          },
        )
      }
      return {
        target,
        version: saved.version,
        source,
        notice: created
          ? { tone: 'ok', text: `Saved as version ${saved.version}.${intervening}` }
          : { tone: 'info', text: `No changes: identical to version ${saved.version}, so nothing was saved.` },
      }
    } catch (error) {
      if (error instanceof ApiError && error.status === 422) setProblems(keyed(document, error.errors))
      else setFailure(`Could not save: ${describeError(error)} Your edit is still here.`)
      return null
    }
  }

  /**
   * Move to the saved workflow's own URL after a first save. An edit made while it was saving is not in that version:
   * it comes along, unsaved, over the version it made.
   */
  function replaceAfterSave(saved: { source: string }, href: string, notice: Notice) {
    const now = live.current.text
    setLeaveGuard(null)
    if (now === saved.source) return onReplace(href, notice)
    onReplace(href, { tone: 'info', text: `${notice.text} What you changed while it saved is kept below, not saved yet.` }, now)
  }

  /** Whether saving the text now would switch a trigger on or change it, so Save asks first. */
  function wouldArm(): boolean {
    const document = parseWorkflow(text)
    return kind === 'workflow' && document !== null && armsTrigger(document, loaded?.latestDocument as WorkflowDoc | null)
  }

  async function save(confirmed = false) {
    setFailure(null)
    if (!confirmed && wouldArm()) return ask('save')
    setConfirming(null)
    setSaving(true)
    try {
      const saved = await saveVersion()
      if (!saved) return
      if (kind !== 'workflow') {
        setLeaveGuard(null)
        onSaved(definitionHref(kind, saved.target), saved.notice)
      } else if (inPlace) {
        setSaveNotice(saved.notice)
      } else {
        replaceAfterSave(saved, editorHref(saved.target), saved.notice)
      }
    } catch (error) {
      setFailure(`Could not save: ${describeError(error)} Your edit is still here.`)
    } finally {
      setSaving(false)
    }
  }

  /** Run: the typed input checked first, then a save if the canvas isn't a saved version, then a run of that version. */
  async function runIt(confirmed = false) {
    setFailure(null)
    const document = parseWorkflow(text)
    if (!document || !loaded || !canvasCanEdit(document)) {
      await check(text, 'Checked: no problems, but the canvas can’t show this document, so it can’t run from here.') // says what is wrong
      return
    }
    const inputs = document.inputs ?? []
    const { body, errors } = runInput(inputs, runInputValues)
    setRunFieldErrors(errors)
    setRunFormErrors([])
    const wrong = inputs.find((input) => errors[input.name])
    if (wrong) {
      showRuns(`run-input-${wrong.name}`)
      return // nothing is saved for a blank field
    }
    if (needsSave && !confirmed && wouldArm()) return ask('run')
    setConfirming(null)
    let target = slug
    let version = loaded.from
    let saved: Awaited<ReturnType<typeof saveVersion>> = null
    try {
      if (needsSave) {
        setPhase('saving')
        saved = await saveVersion()
        if (!saved) return
        target = saved.target
        version = saved.version
      }
      setPhase('starting')
      try {
        const started = await startWorkflowRun(target!, body, version!)
        if (saved && !inPlace) {
          replaceAfterSave(saved, editorHref(target!, started.id), saved.notice)
          return
        }
        setSaveNotice(saved?.notice ?? null)
        onRunChange(started.id)
        showRuns('heading')
      } catch (failure) {
        const refused = runErrors(failure, inputs, document)
        if (saved && !inPlace) {
          // Saved, but the editor moves to its new URL: say why the run didn't start there.
          replaceAfterSave(saved, editorHref(target!), {
            tone: 'info',
            text: `${saved.notice.text} The run was not started: ${[...Object.entries(refused.fields).map(([name, message]) => `${name}: ${message}`), ...refused.form].join(' ')}`,
          })
          return
        }
        if (saved) setSaveNotice(saved.notice)
        setRunFieldErrors(refused.fields)
        setRunFormErrors(refused.form)
        const field = inputs.find((input) => refused.fields[input.name])
        showRuns(field ? `run-input-${field.name}` : 'heading')
      }
    } catch (error) {
      setFailure(`Could not save: ${describeError(error)} Your edit is still here.`)
    } finally {
      setPhase(null)
    }
  }

  /** The Runs view, on the canvas (the JSON view has none), with focus where the person is needed. */
  function showRuns(focus: string) {
    if (view !== 'canvas') switchView('canvas')
    setSide('runs')
    setFocusRuns(focus)
  }

  function ask(what: 'save' | 'run') {
    askedFrom.current = globalThis.document.activeElement instanceof HTMLElement ? globalThis.document.activeElement : null
    setConfirming(what)
  }

  function notNow() {
    const fallback = confirming === 'run' ? runButton : saveButton
    setConfirming(null)
    ;(askedFrom.current?.isConnected ? askedFrom.current : fallback.current)?.focus()
  }

  /** The API's "path: message" errors, each workflow problem keyed to its step in the document that was sent. */
  function keyed(sent: Record<string, unknown>, errors: string[]): Problem[] {
    return errors.map(splitError).map((problem) =>
      kind === 'workflow' && problem.path !== null ? { ...problem, ...splitStepPath(sent as WorkflowDoc, problem.path) } : problem,
    )
  }

  /** Workflows: what saving would say, without saving. */
  async function check(source = text, passed = 'Checked: no problems. Nothing was saved.') {
    setFailure(null)
    setChecking(true)
    let sent: Record<string, unknown> | null = null
    try {
      const prepared = await prepare(source)
      if (!prepared) return
      sent = prepared.document
      await checkWorkflow(prepared.target, prepared.document)
      if (live.current.text !== source) return // edited or undone since: it says nothing about what is shown
      setProblems([])
      setCanvasNotice(passed)
    } catch (error) {
      if (live.current.text !== source) return
      if (error instanceof ApiError && error.status === 422 && sent) setProblems(keyed(sent, error.errors))
      else setFailure(`Could not check: ${describeError(error)}`)
    } finally {
      setChecking(false)
    }
  }

  const backHref = draft !== null ? '/library/assistant' : slug ? definitionHref(kind, slug, { version: from }) : '/library'
  if (loadError) {
    return (
      <article className="page">
        <h1>Editing {name}</h1>
        <p className="banner banner-error" role="alert">
          {draft !== null ? `Draft #${draft} could not be loaded: ` : `Could not load ${name}: `}
          {loadError}
        </p>
        {draft !== null && (
          <button type="button" className="link-button" onClick={() => onCancel(backHref)}>
            Back to the assistant
          </button>
        )}
      </article>
    )
  }
  if (!loaded) {
    return (
      <article className="page">
        <p className="muted">Loading {name}…</p>
      </article>
    )
  }

  let current: Record<string, unknown> = {}
  try {
    current = JSON.parse(text) as Record<string, unknown>
  } catch {
    // problems are described against the last saved shape
  }
  const scan = scanJson(text)
  const located = (problems ?? []).map((problem) => {
    if (problem.offset !== undefined) return { problem, line: lineColumn(text, problem.offset).line, offset: problem.offset, exact: true }
    const path = currentPath(current as WorkflowDoc, problem)
    if (!path || isInstructions(kind, path)) return { problem, line: null }
    const found = locate(scan, path)
    return { problem, line: found ? lineColumn(text, found.span.start).line : null, offset: found?.span.start, exact: found?.exact }
  })
  const stepProblems: Record<string, number> = {}
  for (const problem of problems ?? []) {
    if (problem.step) stepProblems[problem.step] = (stepProblems[problem.step] ?? 0) + 1
  }
  const canvasProblems: CanvasProblem[] = (problems ?? [])
    .filter((problem) => problem.step !== undefined)
    .map((problem) => ({ step: problem.step ?? null, rest: problem.rest ?? '', message: problem.message }))
  // Described where the step is now: "assess › judge › input.candidates".
  const where = (problem: Problem) => {
    const path = currentPath(current as WorkflowDoc, problem)
    if (path) return describePath(current as WorkflowDoc, path)
    if (problem.step) return [`${problem.step} (removed)`, problem.rest].filter(Boolean).join(' › ')
    return 'Document'
  }
  const parsedWorkflow = kind === 'workflow' && scan.error === null && canvasCanEdit(current)
  const syntaxLine = scan.error ? lineColumn(text, scan.error.offset).line : null
  const isWorkflow = kind === 'workflow'
  const shownView: EditorView = view // a skill's `canvas` view is its form
  const skillDocument = !isWorkflow && scan.error === null && isObject(current) ? (current as SkillDoc) : null
  // What saving replaces: the version whose trigger is live, whichever one the edit started from.
  const latestDocument = loaded.latestDocument as WorkflowDoc | null
  const followedRun = followed.run ?? null
  const nextVersion = (loaded.latest ?? 0) + 1
  const stale = followedRun !== null && (followedRun.workflow_version !== loaded.from || dirty)
  const staleText = !followedRun
    ? ''
    : dirty
      ? `These results are from version ${followedRun.workflow_version}. The canvas has changed since; Run saves it as version ${nextVersion} and runs that.`
      : fromOlder
        ? `These results are from version ${followedRun.workflow_version}; you're editing version ${loaded.from}. Run saves it as version ${nextVersion} and runs that.`
        : `These results are from version ${followedRun.workflow_version}; the canvas is version ${loaded.from}.`
  const runLabel =
    phase === 'saving' ? 'Saving…' : phase === 'starting' ? 'Starting…' : needsSave ? `Save as v${nextVersion} and run` : `Run v${loaded.from}`
  const runDisabled = phase !== null || saving || followed.active
  const marks =
    followedRun && parsedWorkflow
      ? runMarks(followedRun, current as WorkflowDoc, runVersion ? new Set(allSteps({ steps: runVersion }).map((step) => step.id)) : null, stale)
      : null

  return (
    <article className={`page definition-editor${kind === 'workflow' ? ' has-preview' : ''}`}>
      <header className="coverage-header">
        <div>
          <h1>{slug ? `Editing ${slug}` : `New ${kind}`}</h1>
          <p className="muted small">
            {slug
              ? `From version ${loaded.from}. Saving makes version ${(loaded.latest ?? 0) + 1}; earlier versions never change.`
              : 'Saving makes version 1 of the slug in the document.'}
          </p>
        </div>
        <div className="coverage-actions">
          <button
            type="button"
            ref={saveButton}
            className={isWorkflow ? 'secondary' : undefined}
            onClick={() => void save()}
            disabled={saving || phase !== null || (slug !== null && !dirty && !fromOlder && draft === null)}
          >
            {saving ? 'Saving…' : 'Save'}
          </button>
          {isWorkflow && (
            <button type="button" ref={runButton} onClick={() => void runIt()} disabled={runDisabled}>
              {runLabel}
            </button>
          )}
          {isWorkflow && (
            <button type="button" className="secondary" onClick={() => void check()} disabled={checking || saving}>
              {checking ? 'Checking…' : 'Check'}
            </button>
          )}
          <button type="button" className="secondary" onClick={() => onCancel(backHref)}>
            {isWorkflow ? 'Close' : 'Cancel'}
          </button>
        </div>
      </header>
      {saveNotice && (
        <p className={`banner banner-${saveNotice.tone}`} role="status">
          {saveNotice.text}
        </p>
      )}
      {confirming && isObject(current) && (
        <div
          className="save-confirm"
          role="alertdialog"
          aria-labelledby="save-confirm-question"
          onKeyDown={(event) => event.key === 'Escape' && notNow()}
        >
          <div id="save-confirm-question">
            <TriggerChange document={current as WorkflowDoc} base={latestDocument} latest={loaded.latest} subject="Saving" />
          </div>
          <div className="form-actions">
            <button type="button" ref={confirmButton} onClick={() => void (confirming === 'run' ? runIt(true) : save(true))}>
              {confirming === 'run' ? `Save as v${nextVersion} and run` : `Save as v${nextVersion}`}
            </button>
            <button type="button" className="secondary" onClick={notNow}>
              Not now
            </button>
          </div>
        </div>
      )}
      {slug !== null && !dirty && !fromOlder && <p className="muted small">No changes yet.</p>}
      {loaded.draft && (
        <DraftBanner noun={kind} draft={loaded.draft} latest={loaded.latest} versionHref={(version) => definitionHref(kind, loaded.draft!.slug, { version })} />
      )}
      <SaveSkillsFirst drafts={loaded.skillDrafts} />
      {(loaded.draft || anyApplied) && (
        <DraftApproval
          kind={kind}
          text={text}
          document={current}
          instructions={instructions}
          parses={scan.error === null}
          base={latestDocument}
          latest={loaded.latest}
        />
      )}
      {fromOlder && !loaded.draft && (
        <p className="banner banner-info">
          You're editing version {loaded.from}; the latest is version {loaded.latest}. Saving makes it the newest version.
        </p>
      )}
      {dirty && loaded.from !== null && (
        <EditChanges
          version={loaded.from}
          open={loaded.draft !== null || anyApplied}
          before={whole(kind, JSON.parse(loaded.text) as Record<string, unknown>, loaded.instructions)}
          after={scan.error === null && isObject(current) ? whole(kind, current, instructions) : null}
        />
      )}
      {failure && (
        <p className="banner banner-error" role="alert">
          {failure}
        </p>
      )}
      {problems && problems.length > 0 && (
        <section className="problems panel" aria-labelledby="problems-heading">
          <h2 id="problems-heading" tabIndex={-1} ref={problemsHeading}>
            {problems.length} problem{problems.length === 1 ? '' : 's'}. Nothing was saved.
          </h2>
          <ul className="problems-list">
            {located.map(({ problem, line, offset, exact }, index) => (
              <li key={index}>
                <span className="problem-where">
                  {where(problem)}
                  {currentPath(current as WorkflowDoc, problem) !== where(problem) && (
                    <code className="muted"> {currentPath(current as WorkflowDoc, problem)}</code>
                  )}
                  {exact === false && <span className="muted"> (missing)</span>}
                </span>
                <span className="problem-message">{problem.message}</span>
                <span className="problem-links">
                  {isWorkflow && problem.step && stepPath(current as WorkflowDoc, problem.step) !== null && (
                    <button
                      type="button"
                      className="link-button"
                      onClick={() => {
                        switchView('canvas')
                        selectStep(problem.step!)
                      }}
                    >
                      Show {problem.step}
                    </button>
                  )}
                  {line !== null && offset !== undefined && (
                    <button type="button" className="link-button" onClick={() => showLine(offset)}>
                      Line {line}
                    </button>
                  )}
                </span>
                {isInstructions(kind, problem.path) && shownView === 'json' && (
                  <button type="button" className="link-button" onClick={() => prose.current?.focus()}>
                    Go to instructions
                  </button>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
      <nav className="tabs" aria-label="Editor views">
        {(['canvas', 'json'] as const).map((candidate) => (
          <a
            key={candidate}
            href={viewHref(candidate)}
            className={candidate === shownView ? 'tab is-selected' : 'tab'}
            aria-current={candidate === shownView ? 'page' : undefined}
            onClick={(event) => {
              event.preventDefault()
              switchView(candidate)
            }}
          >
            {candidate === 'json' ? 'JSON' : isWorkflow ? 'Canvas' : 'Form'}
          </a>
        ))}
      </nav>
      {shownView === 'canvas' && !isWorkflow && (
        skillDocument ? (
          <GraphBoundary resetKey={text} fallback="The form can't show this document. Edit it in the JSON view; Save lists what to fix.">
            <SkillForm
              document={{ ...skillDocument, instructions }}
              isNew={slug === null}
              tools={tools}
              problems={problems ?? []}
              onChange={({ instructions: told, ...rest }) => {
                edit(JSON.stringify(rest, null, 2))
                setInstructions(told ?? '')
              }}
            />
          </GraphBoundary>
        ) : (
          <p className="banner banner-error">
            {scan.error ? `The JSON doesn't parse (line ${syntaxLine}): ${scan.error.message}. ` : 'The form needs a JSON object. '}
            <button type="button" className="link-button" onClick={() => (scan.error ? showLine(scan.error.offset) : switchView('json'))}>
              Fix it in the JSON view
            </button>
          </p>
        )
      )}
      {shownView === 'canvas' && isWorkflow && (
        <div className="canvas-editor">
          <div className="canvas-toolbar">
            <button type="button" className="secondary" onClick={undo} disabled={past.length === 0}>
              Undo
            </button>
            <button type="button" className="secondary" onClick={redo} disabled={future.length === 0}>
              Redo
            </button>
            <p className="muted small canvas-notice" role="status">
              {canvasNotice}
            </p>
          </div>
          {parsedWorkflow ? (
            // A last line of defence: whatever the canvas can't handle stays inside it, never unmounting the edit.
            <GraphBoundary resetKey={text} fallback="The canvas can't edit this document. Edit it in the JSON view; Save lists what to fix.">
            <WorkflowCanvas
              document={current as WorkflowDoc}
              isNew={slug === null}
              problems={canvasProblems}
              selected={selected}
              onSelect={selectStep}
              onChange={applyCanvas}
              onNotice={setCanvasNotice}
              onEditJson={() => switchView('json')}
              headingRef={inspectorHeading}
              focusRequest={focusInspector}
              side={side}
              onSide={setSide}
              assistantNote={assistant.waiting ? 'replying' : assistant.awaiting ? 'has a question' : null}
              runNote={runNote(followedRun)}
              runMarks={previewed ? null : marks}
              runs={
                <CanvasRun
                  slug={slug}
                  state={followed}
                  version={runVersion}
                  selected={selected !== null && allSteps(current as WorkflowDoc).some((step) => step.id === selected) ? selected : null}
                  triggerSelected={selected === TRIGGER_NODE}
                  stale={stale}
                  staleText={staleText}
                  unsaved={slug === null}
                  inputs={(current as WorkflowDoc).inputs ?? []}
                  values={runInputValues}
                  errors={runFieldErrors}
                  formErrors={runFormErrors}
                  onValues={setRunInputValues}
                  onRun={() => void runIt()}
                  runLabel={runLabel}
                  runDisabled={runDisabled}
                  headingRef={runsHeading}
                  onNavigate={onCancel}
                />
              }
              preview={
                previewed && {
                  document: previewed.document as WorkflowDoc,
                  marks: marksOf(changesTo(current as WorkflowDoc, previewed.document as WorkflowDoc)),
                }
              }
              onEndPreview={() => setPreviewed(null)}
              catalogVersion={catalogVersion}
              onNewSkill={(place, name) =>
                showSkill({ document: { ...BLANK_SKILL, name, slug: slugFrom(name) }, saved: null, usedBy: [], target: { place }, wires: {}, fromAssistant: false })
              }
              onEditSkill={(skill, step) => void openSkill(skill, { step })}
              skill={
                skillEdit && {
                  edit: skillEdit,
                  shown: skillShown,
                  problems: skillProblems,
                  failure: skillFailure,
                  saving: savingSkill,
                  onChange: (update) => setSkillEdit((edited) => edited && update(edited)),
                  onSave: () => void saveSkill(),
                  onClose: closeSkill,
                  onShow: () => setSkillShown(true),
                }
              }
              assistant={
                <AssistantPanel
                  assistant={assistant}
                  document={current as WorkflowDoc}
                  saved={latestDocument}
                  latest={loaded.latest}
                  isNew={slug === null}
                  selected={selected !== null && parsedWorkflow && allSteps(current as WorkflowDoc).some((step) => step.id === selected) ? selected : null}
                  onClearSelected={() => setSelected(null)}
                  problems={problems?.length ?? 0}
                  isApplied={isApplied}
                  previewing={previewed?.id ?? null}
                  onPreview={setPreviewed}
                  onApply={applyProposal}
                  onReviewSkill={reviewSkill}
                  onNavigate={onCancel}
                />
              }
            />
            </GraphBoundary>
          ) : (
            <p className="banner banner-error">
              {scan.error
                ? `The JSON doesn't parse (line ${syntaxLine}): ${scan.error.message}. `
                : 'The canvas needs a JSON object whose steps, inputs and sub-steps are lists of objects. '}
              Fix it in the JSON view to use the canvas.{' '}
              <button type="button" className="link-button" onClick={() => (scan.error ? showLine(scan.error.offset) : switchView('json'))}>
                {scan.error ? `Go to line ${syntaxLine}` : 'Open the JSON view'}
              </button>
            </p>
          )}
        </div>
      )}
      {shownView === 'json' && (
      <div className="editor-layout">
        <div className="editor-fields">
          {kind === 'skill' && (
            <div className="field">
              <label htmlFor="skill-instructions-input">Instructions</label>
              <textarea
                id="skill-instructions-input"
                ref={prose}
                className="prose-input"
                rows={16}
                value={instructions}
                onChange={(event) => setInstructions(event.target.value)}
              />
            </div>
          )}
          <div className="field">
            <div className="editor-label-row">
              <label htmlFor="definition-json">{kind === 'skill' ? 'Everything else (JSON)' : 'Definition (JSON)'}</label>
              {isWorkflow && <span className="muted small">Canvas edits reformat this text.</span>}
              <button type="button" className="link-button" onClick={format}>
                Format JSON
              </button>
            </div>
            <textarea
              id="definition-json"
              ref={textarea}
              className="code-input definition-json"
              rows={30}
              spellCheck={false}
              value={text}
              aria-invalid={problems && problems.length > 0 ? true : undefined}
              aria-describedby={problems && problems.length > 0 ? 'problems-heading' : undefined}
              onChange={(event) => edit(event.target.value)}
            />
          </div>
        </div>
        {kind === 'workflow' && preview && (
          <aside className="editor-preview" aria-label="Graph preview">
            <h2 className="small muted">Preview</h2>
            <GraphBoundary
              resetKey={preview}
              fallback="The graph can't be drawn until each step has the right shape. Save lists what to fix."
            >
              <Suspense fallback={<p className="muted">Loading graph…</p>}>
                <WorkflowGraph
                  document={preview}
                  selected={null}
                  onSelect={() => {}}
                  problems={stepProblems}
                  toolAccess={(name) => tools?.find((tool) => tool.name === name)?.access}
                />
              </Suspense>
            </GraphBoundary>
          </aside>
        )}
      </div>
      )}
    </article>
  )
}
