/**
 * What the library pages read from skill and workflow documents (format version 1; the authority is
 * api/workflow_engine/definitions.py). Documents being edited may be incomplete, so every field is optional here.
 */

export interface WorkflowInputDoc {
  name: string
  type: string
  description?: string
  required?: boolean
}

export interface ConditionDoc {
  value: string
  in?: unknown[]
  not_in?: unknown[]
}

export interface StepDoc {
  id: string
  type: 'tool' | 'skill' | 'agent' | 'for_each'
  tool?: string
  skill?: string
  input?: Record<string, unknown>
  when?: ConditionDoc
  items?: string
  max_items?: number
  steps?: StepDoc[]
}

/** What starts a workflow besides a person (workflow_engine/definitions.py). Only the latest version's trigger is live. */
export type TriggerDoc =
  | { type: 'manual' }
  | { type: 'new_article'; input: string }
  | { type: 'schedule'; daily_at: string | string[]; days?: Day[]; input?: Record<string, unknown> }

/** Days of the week as a schedule names them, in week order. */
export const DAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'] as const
export type Day = (typeof DAYS)[number]
export const DAY_NAMES: Record<Day, string> = { mon: 'Mon', tue: 'Tue', wed: 'Wed', thu: 'Thu', fri: 'Fri', sat: 'Sat', sun: 'Sun' }
export const WEEKDAYS: Day[] = ['mon', 'tue', 'wed', 'thu', 'fri']

/**
 * A schedule's times of day, sorted ("07:00" or ["09:00", "17:00"] in the document). Tolerates a half-edited document
 * (anything else is no times), since banners read drafts before the API has checked them.
 */
export function scheduleTimes(trigger: { daily_at?: unknown }): string[] {
  const value = trigger.daily_at
  const times = Array.isArray(value) ? value : [value]
  return [...new Set(times.filter((time): time is string => typeof time === 'string'))].sort()
}

/** A schedule's days in week order; undefined (every day) for none, all seven, or anything that isn't a list. */
export function scheduleDays(trigger: { days?: unknown }): Day[] | undefined {
  if (!Array.isArray(trigger.days)) return undefined
  const days = DAYS.filter((day) => (trigger.days as unknown[]).includes(day))
  return days.length === 0 || days.length === DAYS.length ? undefined : days
}

/** "a, b and c". */
export function listed(words: string[]): string {
  return words.length <= 1 ? (words[0] ?? '') : `${words.slice(0, -1).join(', ')} and ${words.at(-1)}`
}

/** "every day", "on weekdays", "at weekends", "on Mon, Wed and Fri". */
export function daysText(days: Day[] | undefined): string {
  const chosen = Array.isArray(days) ? DAYS.filter((day) => days.includes(day)) : [...DAYS]
  if (chosen.length === DAYS.length) return 'every day'
  if (chosen.join() === WEEKDAYS.join()) return 'on weekdays'
  if (chosen.join() === 'sat,sun') return 'at weekends'
  return `on ${listed(chosen.map((day) => DAY_NAMES[day]))}`
}

export interface WorkflowDoc {
  slug?: string
  name?: string
  description?: string
  trigger?: TriggerDoc
  inputs?: WorkflowInputDoc[]
  limits?: { token_budget?: number }
  steps?: StepDoc[]
}

export interface SchemaDoc {
  type?: string
  description?: string
  properties?: Record<string, SchemaDoc>
  required?: string[]
  items?: SchemaDoc
  enum?: unknown[]
  minimum?: number
  maximum?: number
  minLength?: number
  maxLength?: number
  minItems?: number
  maxItems?: number
}

export interface SkillDoc {
  slug?: string
  name?: string
  description?: string
  instructions?: string
  model_tier?: 'fast' | 'strong'
  input_schema?: SchemaDoc
  output_schema?: SchemaDoc
  allowed_tools?: string[]
  limits?: { max_output_tokens?: number; max_turns?: number; max_step_tokens?: number }
}

export const KIND_TEXT = { tool: 'Tool', skill: 'Skill', agent: 'Agent', for_each: 'Loop' } as const

/** The skill a skill or agent step runs. */
export function skillOf(step: StepDoc): string | null {
  return (step.type === 'skill' || step.type === 'agent') && step.skill ? step.skill : null
}

/** What an agent skill may do: "may call catalog_candidates · up to 6 turns and 120,000 tokens". */
export function agentLimitsText(limits: { allowed_tools?: string[] | null; max_turns?: number | null; max_step_tokens?: number | null }): string {
  const tools = limits.allowed_tools?.length ? `may call ${limits.allowed_tools.join(', ')}` : 'calls no tools'
  const turns = limits.max_turns ? ` · up to ${limits.max_turns} turns` : ''
  const tokens = limits.max_step_tokens ? `${turns ? ' and' : ' · up to'} ${limits.max_step_tokens.toLocaleString('en-US')} tokens` : ''
  return tools + turns + tokens
}

export const TIER_TEXT: Record<string, string> = { fast: 'fast model', strong: 'strong model' }

/** A step input reference, as workflow_engine/references.py parses it; null for a literal or a malformed one. */
export interface Reference {
  root: 'input' | 'steps' | 'item'
  stepId: string | null
  path: string[]
}

export function parseReference(value: unknown): Reference | null {
  if (typeof value !== 'string' || !value.startsWith('$') || value.startsWith('$$')) return null
  const parts = value.slice(1).split('.')
  if (parts.some((part) => part === '')) return null
  if (parts[0] === 'input' && parts.length >= 2) return { root: 'input', stepId: null, path: parts.slice(1) }
  if (parts[0] === 'steps' && parts.length >= 3 && parts[2] === 'output') {
    return { root: 'steps', stepId: parts[1], path: parts.slice(3) }
  }
  if (parts[0] === 'item') return { root: 'item', stepId: null, path: parts.slice(1) }
  return null
}

/** A reference without its `$` and `steps.` prefixes: "candidates.output.candidates", "input.article_id", "item". */
export function referenceText(reference: Reference): string {
  if (reference.root === 'steps') return [reference.stepId, 'output', ...reference.path].join('.')
  return [reference.root, ...reference.path].join('.')
}

/** Every `$steps` reference a step reads, with where it reads it: its inputs, its `when` and a for_each's items. */
export function stepReferences(step: StepDoc): { field: string; reference: Reference }[] {
  const found: { field: string; reference: Reference }[] = []
  for (const [field, value] of Object.entries(step.input ?? {})) {
    const reference = parseReference(value)
    if (reference) found.push({ field, reference })
  }
  const when = step.when && parseReference(step.when.value)
  if (when) found.push({ field: 'when', reference: when })
  const items = step.type === 'for_each' ? parseReference(step.items) : null
  if (items) found.push({ field: 'items', reference: items })
  return found
}

/** A value in a sentence. A string that would read as another type ("true", "5", "") keeps its quotes: the engine
 * compares by JSON type. */
/** A value as written in a condition: a string that would read as another type keeps its quotes ("true", "5"). */
export function literalText(value: unknown): string {
  if (typeof value !== 'string') return JSON.stringify(value)
  return /^(|true|false|null|-?\d+(\.\d+)?)$/.test(value) ? `"${value}"` : value
}

function subjectText(value: string): string {
  const reference = parseReference(value)
  return reference ? referenceText(reference) : value
}

/** "is low", "is one of low, medium", "is not low". */
function predicateText(when: ConditionDoc): string {
  const negated = when.in === undefined
  const values = (negated ? when.not_in : when.in) ?? []
  const listed = values.map(literalText)
  return listed.length === 1
    ? `${negated ? 'is not' : 'is'} ${listed[0]}`
    : `${negated ? 'is none of' : 'is one of'} ${listed.join(', ')}`
}

/** A `when` condition in words: "Only when existing.output.needed is true". */
export function conditionText(when: ConditionDoc): string {
  return `Only when ${subjectText(when.value)} ${predicateText(when)}`
}

const COMPARED = 200 // characters of a compared value shown in a sentence

/** What a run's condition compared: "existing.output.needed was false". The value can be fetched text. */
export function comparedText(decision: { reference: string; compared: unknown }): string {
  const { compared } = decision
  const text = compared === null || compared === undefined ? 'not given' : literalText(compared)
  return `${subjectText(decision.reference)} was ${text.length > COMPARED ? `${text.slice(0, COMPARED)}…` : text}`
}

/** Why a run skipped a step: "Skipped: existing.output.needed was false; it runs only when it is true." `when` is the
 * step's condition, when the definition is at hand. */
export function skippedText(decision: { reference: string; compared: unknown }, when: ConditionDoc | undefined): string {
  return `Skipped: ${comparedText(decision)}${when ? `; it runs only when it ${predicateText(when)}` : ''}.`
}

/** The trigger in one sentence, for the definition page and the canvas. */
export function triggerText(trigger: TriggerDoc | undefined): string {
  if (trigger?.type === 'new_article') return 'Runs for each new article that passes the priority gate.'
  if (trigger?.type === 'schedule') return `Runs ${daysText(scheduleDays(trigger))} at ${listed(scheduleTimes(trigger))} UTC.`
  return 'Runs only when someone starts it.'
}

/** What a trigger fired for: "article:12", "schedule:2026-12-04", or "schedule:2026-12-04T09:00" with several times. */
export function firedFor(trigger: { type: string; key: string }): { text: string; articleId: number | null } {
  const value = trigger.key.slice(trigger.key.indexOf(':') + 1) // only the first colon: a time has its own
  if (trigger.type === 'new_article') return { text: `new article #${value}`, articleId: Number(value) || null }
  if (trigger.type === 'schedule') {
    const [date, time] = value.split('T')
    return { text: `the schedule (${time ? `${date} ${time} UTC` : date})`, articleId: null }
  }
  return { text: trigger.type, articleId: null }
}

/** What queued a run, from its trigger fire; null for a run someone started. */
export function queuedBy(trigger: { type: string; key: string } | null | undefined): { text: string; articleId: number | null } | null {
  if (!trigger) return null
  const { text, articleId } = firedFor(trigger)
  return { text: `Queued by ${text}`, articleId }
}

/**
 * A stored version's top-level steps, read defensively: a version can stop reading as a workflow (the run route answers
 * 409 then), so only objects with a string id are kept, and a for_each's `steps` only when they are such a list.
 */
export function storedSteps(document: unknown): StepDoc[] {
  const read = (value: unknown): StepDoc[] =>
    Array.isArray(value)
      ? value.flatMap((step) =>
          typeof step === 'object' && step !== null && typeof (step as StepDoc).id === 'string'
            ? [{ ...(step as StepDoc), steps: read((step as StepDoc).steps) }]
            : [],
        )
      : []
  return typeof document === 'object' && document !== null ? read((document as WorkflowDoc).steps) : []
}

/** Every step in document order, each for_each followed by its sub-steps. */
export function allSteps(document: WorkflowDoc): StepDoc[] {
  return (document.steps ?? []).flatMap((step) => [step, ...(step.type === 'for_each' ? (step.steps ?? []) : [])])
}

/** An API error "field.path: message", split; `path` is null for an error about the whole document. */
export function splitError(error: string): { path: string | null; message: string } {
  const match = /^([A-Za-z0-9_$.-]+): (.*)$/s.exec(error)
  return match ? { path: match[1], message: match[2] } : { path: null, message: error }
}

/** An error path in the ids the engineer wrote: "steps.4.steps.1.input.candidates" -> "assess › judge › input.candidates". */
export function describePath(document: WorkflowDoc | SkillDoc, path: string): string {
  const segments = path.split('.')
  const names: string[] = []
  let steps = (document as WorkflowDoc).steps
  let index = 0
  while (segments[index] === 'steps' && /^\d+$/.test(segments[index + 1] ?? '') && Array.isArray(steps)) {
    const step = steps[Number(segments[index + 1])]
    if (!step) break
    names.push(typeof step.id === 'string' && step.id ? step.id : `step ${Number(segments[index + 1]) + 1}`)
    steps = step.steps
    index += 2
  }
  const rest = segments.slice(index).join('.')
  return [...names, rest].filter(Boolean).join(' › ')
}

/**
 * Whether the canvas can work on a parsed document: arrays where the format has arrays, objects in them. Anything else
 * (a half-edited `"steps": {}`) is edited in the JSON view, which says so; the canvas would otherwise fail outright.
 */
export function canvasCanEdit(document: unknown): document is WorkflowDoc {
  const isObject = (value: unknown) => typeof value === 'object' && value !== null && !Array.isArray(value)
  const listOfObjects = (value: unknown) => value === undefined || (Array.isArray(value) && value.every(isObject))
  if (!isObject(document)) return false
  const { steps, inputs } = document as { steps?: unknown; inputs?: unknown }
  return (
    listOfObjects(inputs) &&
    listOfObjects(steps) &&
    ((steps as StepDoc[] | undefined) ?? []).every((step) => step.type !== 'for_each' || listOfObjects(step.steps))
  )
}

/** The innermost step an error path is about ("steps.4.steps.1.input.x" -> "judge"), for marking it in the graph. */
export function stepOfPath(document: WorkflowDoc, path: string): string | null {
  return splitStepPath(document, path).step
}

/**
 * An error path split into the step it is about and the rest ("steps.4.steps.1.input.x" -> judge, "input.x"), so a
 * problem stays on its step when the canvas later moves steps around; `step` is null for the workflow's own fields.
 */
export function splitStepPath(document: WorkflowDoc, path: string): { step: string | null; rest: string } {
  const segments = path.split('.')
  let steps = document.steps
  let step: string | null = null
  let used = 0
  for (let index = 0; segments[index] === 'steps' && /^\d+$/.test(segments[index + 1] ?? '') && Array.isArray(steps); index += 2) {
    const found = steps[Number(segments[index + 1])]
    if (!found || typeof found.id !== 'string') break
    step = found.id
    steps = found.steps
    used = index + 2
  }
  return { step, rest: segments.slice(used).join('.') }
}

/** The error path of a step where it is now ("judge" -> "steps.4.steps.1"), or null when it is gone. */
export function stepPath(document: WorkflowDoc, id: string): string | null {
  const top = Array.isArray(document.steps) ? document.steps : []
  for (const [index, step] of top.entries()) {
    if (step?.id === id) return `steps.${index}`
    const inner = step?.type === 'for_each' && Array.isArray(step.steps) ? step.steps.findIndex((sub) => sub?.id === id) : -1
    if (inner >= 0) return `steps.${index}.steps.${inner}`
  }
  return null
}

/** A note the library shows once after a save ("Saved as version 5."). */
export interface Notice {
  tone: 'ok' | 'info'
  text: string
}

/** The views of a definition page, kept in the URL as `?view=`; the first is the default. */
export const DEFINITION_VIEWS = {
  workflow: [
    { id: 'graph', label: 'Graph' },
    { id: 'json', label: 'JSON' },
    { id: 'runs', label: 'Runs' },
    { id: 'history', label: 'History' },
  ],
  skill: [
    { id: 'overview', label: 'Overview' },
    { id: 'json', label: 'JSON' },
    { id: 'history', label: 'History' },
  ],
} as const satisfies Record<'workflow' | 'skill', readonly { id: string; label: string }[]>

export function parseDefinitionView(kind: 'workflow' | 'skill', search: string): string {
  const view = new URLSearchParams(search).get('view')
  const views: readonly { id: string }[] = DEFINITION_VIEWS[kind]
  return views.some((candidate) => candidate.id === view) ? view! : views[0].id
}

/** Short platform names for lists, where no explanation has been fetched (the server's `_SHORT_NAMES`). */
export const HUNTING_PLATFORMS: Record<string, string> = { defender: 'Defender XDR', xsiam: 'XSIAM' }
