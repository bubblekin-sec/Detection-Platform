/** What an assistant's proposed workflow changes about the one open in the editor, step by step. Pure. */

import { allSteps, type StepDoc, type WorkflowDoc } from './definitions'
import { diffLines } from './diff'

export interface ProposedChange {
  added: string[] // step ids, in the proposal's order
  removed: string[]
  changed: string[]
  moved: string[]
  settings: string[] // the workflow's own fields that differ, in words
}

const SETTINGS: [string, (document: WorkflowDoc) => unknown][] = [
  ['name', (document) => document.name ?? ''],
  ['slug', (document) => document.slug ?? ''],
  ['description', (document) => document.description ?? ''],
  ['trigger', (document) => trigger(document.trigger)],
  // The stored form fills in `required` and an empty description.
  ['inputs', (document) => (document.inputs ?? []).map((input) => ({ required: true, description: '', ...input }))],
  ['token budget', (document) => document.limits?.token_budget ?? 100000],
]

function trigger(value: unknown): unknown {
  const given = (typeof value === 'object' && value !== null ? value : {}) as Record<string, unknown>
  if (given.type === undefined || given.type === 'manual') return { type: 'manual' }
  if (given.type !== 'schedule') return given
  const times = Array.isArray(given.daily_at) && given.daily_at.length === 1 ? given.daily_at[0] : given.daily_at
  return { input: {}, ...given, daily_at: times }
}

/** A value written one way whatever order its fields are in. */
function canonical(value: unknown): string {
  return JSON.stringify(value, (_key, inner: unknown) =>
    typeof inner === 'object' && inner !== null && !Array.isArray(inner)
      ? Object.fromEntries(Object.entries(inner).sort(([a], [b]) => (a < b ? -1 : 1)))
      : inner,
  )
}

/** A step's own content, defaults filled in as the stored form has them; a loop's sub-steps are steps of their own. */
function content(step: StepDoc): string {
  const { steps: _steps, ...own } = step
  return canonical(step.type === 'for_each' ? { max_items: 50, ...own } : { input: {}, ...own })
}

/** Each step with the loop it is in, in execution order. */
function order(document: WorkflowDoc): { id: string; parent: string }[] {
  return (document.steps ?? []).flatMap((step) => [
    { id: step.id, parent: '' },
    ...(step.type === 'for_each' ? (step.steps ?? []).map((sub) => ({ id: sub.id, parent: step.id })) : []),
  ])
}

/** A whole document, defaults filled in as the stored form has them and everything else as it is written. */
function whole(document: WorkflowDoc): string {
  const step = (found: StepDoc): unknown =>
    found.type === 'for_each' ? { max_items: 50, ...found, steps: (found.steps ?? []).map(step) } : { input: {}, ...found }
  const given = document.trigger as Record<string, unknown> | undefined
  return canonical({
    format_version: 1, kind: 'workflow', description: '', ...document,
    trigger: given?.type === 'schedule' ? trigger(given) : { type: 'manual', ...given },
    inputs: (document.inputs ?? []).map((input) => ({ required: true, description: '', ...input })),
    limits: { token_budget: 100000, ...document.limits },
    steps: (document.steps ?? []).map(step),
  })
}

export function changesTo(current: WorkflowDoc, proposed: WorkflowDoc): ProposedChange {
  const change = named(current, proposed)
  // Something else differs: a field the format doesn't have, or two steps with one id, which a correction takes out.
  if (isEmpty(change) && whole(current) !== whole(proposed)) change.settings.push('document structure')
  return change
}

function named(current: WorkflowDoc, proposed: WorkflowDoc): ProposedChange {
  const before = new Map(allSteps(current).map((step) => [step.id, step]))
  const after = new Map(allSteps(proposed).map((step) => [step.id, step]))
  const kept = (document: WorkflowDoc) =>
    order(document)
      .filter(({ id }) => before.has(id) && after.has(id))
      .map(({ id, parent }) => `${parent}/${id}`)
  const moved = new Set(
    diffLines(kept(current), kept(proposed))
      .filter((line) => line.kind === 'added')
      .map((line) => line.text.split('/')[1]),
  )
  return {
    added: [...after.keys()].filter((id) => !before.has(id)),
    removed: [...before.keys()].filter((id) => !after.has(id)),
    changed: [...after.keys()].filter((id) => before.has(id) && content(before.get(id)!) !== content(after.get(id)!)),
    moved: [...after.keys()].filter((id) => moved.has(id)),
    settings: SETTINGS.filter(([, read]) => canonical(read(current)) !== canonical(read(proposed))).map(([name]) => name),
  }
}

export function isEmpty(change: ProposedChange): boolean {
  return Object.values(change).every((part: string[]) => part.length === 0)
}

/** A word for each step a preview should point out. */
export function marksOf(change: ProposedChange): Record<string, string> {
  return Object.fromEntries([
    ...change.moved.map((id) => [id, 'Moved']),
    ...change.changed.map((id) => [id, change.moved.includes(id) ? 'Changed and moved' : 'Changed']),
    ...change.added.map((id) => [id, 'Added']),
  ])
}

/** The workflow a document's JSON text holds, or null when it doesn't parse to an object. */
export function parseWorkflow(text: string | undefined): WorkflowDoc | null {
  try {
    const value: unknown = JSON.parse(text ?? '')
    return typeof value === 'object' && value !== null && !Array.isArray(value) ? (value as WorkflowDoc) : null
  } catch {
    return null
  }
}
