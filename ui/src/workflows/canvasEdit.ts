/**
 * Edits the canvas makes to a workflow document. Each returns a new document and leaves the one given unchanged, so
 * the editor can keep the canvas and the JSON text as one value. Validation stays with the API: these only keep
 * references consistent where the edit itself would break them (a rename), and say which steps a removal leaves
 * pointing at nothing.
 */

import { allSteps, parseReference, stepReferences, type StepDoc, type TriggerDoc, type WorkflowDoc } from './definitions'

/** Where a step goes: a position at the top level (`parent: null`) or inside a for_each. */
export interface Place {
  parent: string | null
  index: number
}

function clone(document: WorkflowDoc): WorkflowDoc {
  return structuredClone(document)
}

/** The list holding a step, and its index there. */
function locateStep(document: WorkflowDoc, id: string): { list: StepDoc[]; index: number; parent: StepDoc | null } | null {
  const top = document.steps ?? []
  const index = top.findIndex((step) => step.id === id)
  if (index >= 0) return { list: top, index, parent: null }
  for (const step of top) {
    const inner = step.type === 'for_each' ? (step.steps ?? []) : []
    const found = inner.findIndex((sub) => sub.id === id)
    if (found >= 0) return { list: inner, index: found, parent: step }
  }
  return null
}

function listAt(document: WorkflowDoc, parent: string | null): StepDoc[] {
  if (parent === null) return (document.steps ??= [])
  const loop = (document.steps ?? []).find((step) => step.id === parent)
  if (!loop || loop.type !== 'for_each') throw new Error(`'${parent}' is not a for_each step.`)
  return (loop.steps ??= [])
}

export function insertStep(document: WorkflowDoc, step: StepDoc, place: Place): WorkflowDoc {
  const next = clone(document)
  if (place.parent !== null && step.type === 'for_each') throw new Error('A for_each cannot hold another for_each.')
  const list = listAt(next, place.parent)
  list.splice(Math.max(0, Math.min(place.index, list.length)), 0, structuredClone(step))
  return next
}

/** Where a step currently is. */
export function placeOf(document: WorkflowDoc, id: string): Place | null {
  const found = locateStep(document, id)
  return found ? { parent: found.parent?.id ?? null, index: found.index } : null
}

/** A slot: a place a step can be added or dropped, in document order, named for a screen reader and a select. */
export interface Slot {
  place: Place
  label: string // "after article", "inside assess, after candidates"
}

/** Every slot: before the first step, after each step, and inside each for_each before and after each sub-step. */
export function places(document: WorkflowDoc): Slot[] {
  const slots: Slot[] = []
  const top = (document.steps ?? []).filter((step) => step && typeof step.id === 'string')
  slots.push({ place: { parent: null, index: 0 }, label: top.length ? `before ${top[0].id}` : 'as the first step' })
  top.forEach((step, index) => {
    if (step.type === 'for_each') {
      const inner = (step.steps ?? []).filter((sub) => sub && typeof sub.id === 'string')
      slots.push({ place: { parent: step.id, index: 0 }, label: inner.length ? `inside ${step.id}, first` : `inside ${step.id}` })
      inner.forEach((sub, position) => {
        slots.push({ place: { parent: step.id, index: position + 1 }, label: `inside ${step.id}, after ${sub.id}` })
      })
    }
    slots.push({ place: { parent: null, index: index + 1 }, label: `after ${step.id}` })
  })
  return slots
}

/** The two slots either side of a step: dropping it on one of them leaves it where it is. */
export function ownSlots(document: WorkflowDoc, id: string): Place[] {
  const at = placeOf(document, id)
  return at ? [{ parent: at.parent, index: at.index }, { parent: at.parent, index: at.index + 1 }] : []
}

/**
 * The slots a step can move to: not where it already is, never into a loop for a for_each, and never out of its loop
 * for a loop's only sub-step (a for_each needs one).
 */
export function movesFor(document: WorkflowDoc, id: string): Slot[] {
  const at = placeOf(document, id)
  const step = allSteps(document).find((candidate) => candidate.id === id)
  if (!at || !step) return []
  const onlySubStep =
    at.parent !== null && ((document.steps ?? []).find((candidate) => candidate.id === at.parent)?.steps ?? []).length <= 1
  return places(document).filter(({ place }) => {
    if (place.parent !== null && step.type === 'for_each') return false
    if (onlySubStep && place.parent !== at.parent) return false
    return !(place.parent === at.parent && (place.index === at.index || place.index === at.index + 1))
  })
}

/**
 * The next slot up or down a step may move to (Move up, Move down, Alt+Up, Alt+Down): one place at a time through
 * the column, into and out of a loop on the way. Null at either end.
 */
export function nudge(document: WorkflowDoc, id: string, direction: -1 | 1): Place | null {
  const at = placeOf(document, id)
  if (!at) return null
  const order = places(document).map(({ place }) => `${place.parent ?? ''}:${place.index}`)
  const before = order.indexOf(`${at.parent ?? ''}:${at.index}`)
  const after = order.indexOf(`${at.parent ?? ''}:${at.index + 1}`)
  const allowed = movesFor(document, id).map((slot) => ({ slot, position: order.indexOf(`${slot.place.parent ?? ''}:${slot.place.index}`) }))
  const found =
    direction === -1
      ? allowed.filter(({ position }) => position < before).at(-1)
      : allowed.find(({ position }) => position > after)
  return found?.slot.place ?? null
}

/**
 * Moves a step to a slot (`slot.index` counts the step where it is now). Refused, with the reason, when it would
 * empty a for_each or put a for_each inside one.
 */
export function moveToSlot(document: WorkflowDoc, id: string, slot: Place): WorkflowDoc {
  const at = placeOf(document, id)
  if (!at) throw new Error(`No step '${id}'.`)
  if (at.parent !== null && slot.parent !== at.parent) {
    const loop = (document.steps ?? []).find((step) => step.id === at.parent)
    if ((loop?.steps ?? []).length <= 1) throw new Error(`${at.parent} needs at least one sub-step.`)
  }
  const index = slot.parent === at.parent && slot.index > at.index ? slot.index - 1 : slot.index
  return moveStep(document, id, { parent: slot.parent, index })
}

/** `place.index` is the position in the target list once the step has been taken out of its current one. */
export function moveStep(document: WorkflowDoc, id: string, place: Place): WorkflowDoc {
  const next = clone(document)
  const found = locateStep(next, id)
  if (!found) throw new Error(`No step '${id}'.`)
  const [step] = found.list.splice(found.index, 1)
  if (place.parent !== null && (step.type === 'for_each' || place.parent === id)) {
    throw new Error('A for_each cannot hold another for_each.')
  }
  const list = listAt(next, place.parent)
  list.splice(Math.max(0, Math.min(place.index, list.length)), 0, step)
  return next
}

/** The steps (by id) that still refer to a removed one: they will fail validation until rewired. */
export function removeStep(document: WorkflowDoc, id: string): { document: WorkflowDoc; dangling: string[] } {
  const next = clone(document)
  const found = locateStep(next, id)
  if (!found) return { document: next, dangling: [] }
  const [removed] = found.list.splice(found.index, 1)
  const gone = new Set([removed.id, ...(removed.steps ?? []).map((sub) => sub.id)])
  const dangling = allSteps(next)
    .filter((step) => stepReferences(step).some(({ reference }) => reference.stepId !== null && gone.has(reference.stepId)))
    .map((step) => step.id)
  return { document: next, dangling }
}

function rewrite(value: unknown, from: string, to: string): unknown {
  if (typeof value !== 'string') return value
  const prefix = `$steps.${from}.output`
  if (value === prefix || value.startsWith(`${prefix}.`)) return `$steps.${to}.output${value.slice(prefix.length)}`
  return value
}

/** Renames a step and rewrites every `$steps` reference to it (inputs, `when`, a for_each's items). */
export function renameStep(document: WorkflowDoc, from: string, to: string): WorkflowDoc {
  const next = clone(document)
  const found = locateStep(next, from)
  if (!found || from === to) return next
  found.list[found.index].id = to
  for (const step of allSteps(next)) {
    if (step.input) {
      for (const [field, value] of Object.entries(step.input)) step.input[field] = rewrite(value, from, to)
    }
    if (step.when) step.when.value = rewrite(step.when.value, from, to) as string
    if (step.type === 'for_each' && step.items !== undefined) step.items = rewrite(step.items, from, to) as string
  }
  return next
}

/**
 * The steps that read a for_each's whole output (or a part of it) when `id` is one of its sub-steps. Each item's
 * `outputs` there are keyed by sub-step id, so a tool reading them by name (coverage_report's `judge_step`, say)
 * stops finding a renamed sub-step, and no reference can be rewritten for it.
 */
export function loopReaders(document: WorkflowDoc, id: string): { loop: string; readers: string[] } | null {
  const at = placeOf(document, id)
  if (!at || at.parent === null) return null
  const loop = at.parent
  const readers = allSteps(document)
    .filter((step) => stepReferences(step).some(({ reference }) => reference.stepId === loop))
    .map((step) => step.id)
  return { loop, readers }
}

/** Renames a run input and rewrites every `$input.<name>` reference to it. */
export function renameInput(document: WorkflowDoc, from: string, to: string): WorkflowDoc {
  const next = clone(document)
  const input = next.inputs?.find((candidate) => candidate.name === from)
  if (!input || from === to) return next
  input.name = to
  const change = (value: unknown) =>
    typeof value === 'string' && (value === `$input.${from}` || value.startsWith(`$input.${from}.`))
      ? `$input.${to}${value.slice(`$input.${from}`.length)}`
      : value
  const trigger = next.trigger
  if (trigger?.type === 'new_article' && trigger.input === from) trigger.input = to
  if (trigger?.type === 'schedule' && trigger.input && from in trigger.input) {
    trigger.input = Object.fromEntries(Object.entries(trigger.input).map(([key, value]) => [key === from ? to : key, value]))
  }
  for (const step of allSteps(next)) {
    if (step.input) for (const [field, value] of Object.entries(step.input)) step.input[field] = change(value)
    if (step.when) step.when.value = change(step.when.value) as string
    if (step.type === 'for_each' && step.items !== undefined) step.items = change(step.items) as string
  }
  return next
}

/**
 * Switches the trigger. A new article goes to the first integer input, or to an `article_id` input added for it; a
 * schedule starts at 06:00 UTC with no fixed input. The API checks the rest (other required inputs, the input values).
 */
export function setTriggerType(document: WorkflowDoc, type: TriggerDoc['type']): WorkflowDoc {
  const next = clone(document)
  if (type === 'manual') next.trigger = { type }
  if (type === 'schedule') next.trigger = { type, daily_at: '06:00', input: {} }
  if (type === 'new_article') {
    const inputs = next.inputs ?? []
    let target = inputs.find((input) => input.type === 'integer')
    if (!target) {
      target = { name: inputs.some((input) => input.name === 'article_id') ? uniqueName(inputs.map((input) => input.name)) : 'article_id', type: 'integer', description: 'The new article.' }
      next.inputs = [...inputs, target]
    }
    next.trigger = { type, input: target.name }
  }
  return next
}

function uniqueName(taken: string[]): string {
  let n = 2
  while (taken.includes(`article_id_${n}`)) n++
  return `article_id_${n}`
}

/** A wiring problem the browser can see before the API is asked: shown in words, never blocking Save. */
export interface WiringNote {
  field: string // "input.<name>", "when" or "items"
  text: string
}

/**
 * The step's references that can't work where the step now is, and the required inputs (`required`, from the tool's
 * or skill's input schema) left unwired. The API's validation stays the authority.
 */
export function wiringNotes(document: WorkflowDoc, id: string, required: string[] = []): WiringNote[] {
  const step = allSteps(document).find((candidate) => candidate.id === id)
  if (!step) return []
  const reachable = sourcesBefore(document, id)
  const exists = new Set(allSteps(document).map((candidate) => candidate.id))
  const inputs = new Set((document.inputs ?? []).map((input) => input.name))
  const notes: WiringNote[] = []
  const check = (field: string, value: unknown) => {
    const reference = parseReference(value)
    if (!reference) return
    if (reference.root === 'item' && !reachable.item) notes.push({ field, text: 'Uses $item outside a for_each.' })
    if (reference.root === 'input' && !inputs.has(reference.path[0])) {
      notes.push({ field, text: `There is no run input ${reference.path[0]}.` })
    }
    const source = reference.stepId
    if (reference.root === 'steps' && source !== null && !reachable.steps.includes(source)) {
      notes.push({
        field,
        text: !exists.has(source)
          ? `Reads ${source}, a step that no longer exists.`
          : source === id
            ? 'Reads its own output.'
            : `Reads ${source}, which doesn't run before it here.`,
      })
    }
  }
  for (const [name, value] of Object.entries(step.input ?? {})) check(`input.${name}`, value)
  if (step.when) check('when', step.when.value)
  if (step.type === 'for_each') check('items', step.items)
  for (const name of required) {
    if (step.type !== 'for_each' && !(name in (step.input ?? {}))) notes.push({ field: `input.${name}`, text: 'Not wired; it is required.' })
  }
  return notes
}

/** Sets one field of a step (`undefined` deletes it). Renames go through `renameStep`. */
export function setStepField<K extends Exclude<keyof StepDoc, 'id'>>(
  document: WorkflowDoc,
  id: string,
  field: K,
  value: StepDoc[K] | undefined,
): WorkflowDoc {
  const next = clone(document)
  const found = locateStep(next, id)
  if (!found) return next
  const step = found.list[found.index]
  if (value === undefined) delete step[field]
  else step[field] = value
  return next
}

/** What a step may read: the steps before it in execution order, and `$item` when it is inside a for_each. */
export function sourcesBefore(document: WorkflowDoc, id: string): { steps: string[]; item: boolean } {
  const earlier: string[] = []
  for (const step of document.steps ?? []) {
    if (step.id === id) return { steps: earlier, item: false }
    if (step.type === 'for_each') {
      const inner: string[] = []
      for (const sub of step.steps ?? []) {
        if (sub.id === id) return { steps: [...earlier, ...inner], item: true }
        inner.push(sub.id)
      }
      // a sub-step's output is only visible inside its loop; later steps read the for_each's own output
    }
    earlier.push(step.id)
  }
  return { steps: earlier, item: false }
}

/** What a step id may be (workflow_engine/definitions.py `Identifier`). */
export const STEP_ID = /^[a-z][a-z0-9_]{0,62}$/

/** A step id (`STEP_ID`) made from a name, not used yet in the document. */
export function uniqueId(document: WorkflowDoc, name: string): string {
  let base = name.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^[^a-z]+/, '').replace(/_+$/, '').slice(0, 56)
  if (!base) base = 'step'
  const taken = new Set(allSteps(document).map((step) => step.id))
  if (!taken.has(base)) return base
  let n = 2
  while (taken.has(`${base}_${n}`)) n++
  return `${base}_${n}`
}
