/**
 * A workflow document as a read-only graph: one top-to-bottom column in execution order, at a fixed scale. Each
 * for_each is a container holding its sub-steps. Only `$steps` references become edges (`$input` and `$item` are
 * listed in the step panel instead, so they don't tangle the column); edges between neighbours run straight down and
 * longer ones loop round in lanes to the right. Pure: WorkflowGraph.tsx draws it with @xyflow/react.
 */

import { places, type Place } from './canvasEdit'
import { allSteps, conditionText, KIND_TEXT, skillOf, stepReferences, type StepDoc, type WorkflowDoc } from './definitions'

export const NODE_WIDTH = 240
const LOOP_PAD = 14
const LOOP_HEADER = 52
const GAP = 28
const STEP_HEIGHT = 70
const WHEN_HEIGHT = 20
const INPUT_ROW = 20
const LANE = 12
const SLOT_GAP = 44 // the canvas: room between steps for an insertion slot at least 40 px high

export const INPUT_NODE = '$input'

export interface GraphNode {
  id: string // the step id, or INPUT_NODE
  kind: 'input' | 'tool' | 'skill' | 'agent' | 'for_each'
  title: string
  subtitle: string
  when: string | null // the condition in words
  parent: string | null // the for_each that holds it
  x: number // relative to the parent, when there is one
  y: number
  width: number
  height: number
  problems: number
  ariaLabel: string
}

export interface GraphEdge {
  id: string
  source: string
  target: string
  when: boolean // every reference behind it is a `when` condition: drawn dashed
  adjacent: boolean // the target comes straight after the source: drawn straight down
  lane: number // for the others, which lane to the right
}

/** An insertion slot (the canvas only), in absolute coordinates: where a step can be added or dropped. */
export interface GraphSlot {
  id: string // "slot:<parent or ''>:<index>"
  place: Place
  label: string
  x: number
  y: number
  width: number
  height: number
}

export interface Graph {
  nodes: GraphNode[]
  edges: GraphEdge[]
  slots: GraphSlot[]
  width: number
  height: number
}

function nodeKind(step: StepDoc): 'tool' | 'skill' | 'agent' {
  return step.type === 'skill' || step.type === 'agent' ? step.type : 'tool'
}

function stepHeight(step: StepDoc): number {
  return STEP_HEIGHT + (step.when ? WHEN_HEIGHT : 0)
}

function subtitle(step: StepDoc, skillLabel: (slug: string) => string): string {
  if (step.type === 'tool') return step.tool ?? 'no tool named'
  if (step.type === 'skill' || step.type === 'agent') {
    const skill = skillOf(step)
    return skill ? skillLabel(skill) : 'no skill named'
  }
  const items = step.items?.startsWith('$') ? step.items.slice(1).replace(/^steps\./, '') : step.items
  return `item in ${items ?? '?'} · up to ${step.max_items ?? 50}`
}

/**
 * `problems`: error counts per step id (the editor's preview); `skillLabel`: how to name a skill ("judge-coverage v2 ·
 * strong model").
 */
export function graphOf(
  document: WorkflowDoc,
  options: { problems?: Record<string, number>; skillLabel?: (slug: string) => string; slots?: boolean } = {},
): Graph {
  const problems = options.problems ?? {}
  const withSlots = options.slots ?? false
  const gap = withSlots ? SLOT_GAP : GAP
  const labels = new Map(places(document).map((slot) => [`${slot.place.parent ?? ''}:${slot.place.index}`, slot.label]))
  const slots: GraphSlot[] = []
  const slot = (parent: string | null, index: number, x: number, y: number, width: number) => {
    const key = `${parent ?? ''}:${index}`
    if (withSlots) slots.push({ id: `slot:${key}`, place: { parent, index }, label: labels.get(key) ?? '', x, y, width, height: SLOT_GAP })
  }
  const skillLabel = options.skillLabel ?? ((slug: string) => slug)
  const steps = (document.steps ?? []).filter((step) => step && typeof step.id === 'string')
  const nodes: GraphNode[] = []
  // Display order per container ('' is the top level), for telling neighbours apart.
  const order = new Map<string, string[]>([['', []]])
  const parentOf = new Map<string, string | null>()
  const total = steps.length
  let y = 0

  const inputs = document.inputs ?? []
  if (inputs.length > 0) {
    const height = 30 + INPUT_ROW * inputs.length
    nodes.push({
      id: INPUT_NODE, kind: 'input', title: 'Run input', parent: null, x: 0, y, width: NODE_WIDTH + 2 * LOOP_PAD, height,
      subtitle: inputs.map((input) => `${input.name}: ${input.type}`).join('\n'), when: null, problems: 0,
      ariaLabel: `Run input: ${inputs.map((input) => `${input.name}, ${input.type}`).join('; ')}`,
    })
    order.get('')!.push(INPUT_NODE)
    y += height + gap
  } else if (withSlots) {
    y += gap
  }
  slot(null, 0, 0, y - gap, NODE_WIDTH + 2 * LOOP_PAD)

  steps.forEach((step, position) => {
    const number = `Step ${position + 1} of ${total}`
    order.get('')!.push(step.id)
    parentOf.set(step.id, null)
    if (step.type === 'for_each') {
      const children = (step.steps ?? []).filter((sub) => sub && typeof sub.id === 'string')
      let inner = LOOP_HEADER
      if (withSlots) {
        slot(step.id, 0, LOOP_PAD, y + inner, NODE_WIDTH)
        inner += gap
      }
      const childNodes = children.map((sub, position) => {
        parentOf.set(sub.id, step.id)
        const node: GraphNode = {
          id: sub.id, kind: nodeKind(sub), title: sub.id, subtitle: subtitle(sub, skillLabel),
          when: sub.when ? conditionText(sub.when) : null, parent: step.id, x: LOOP_PAD, y: inner, width: NODE_WIDTH,
          height: stepHeight(sub), problems: problems[sub.id] ?? 0,
          ariaLabel: `${KIND_TEXT[sub.type] ?? sub.type} step ${sub.id} in ${step.id}${sub.when ? `, ${conditionText(sub.when).toLowerCase()}` : ''}`,
        }
        inner += node.height + gap
        slot(step.id, position + 1, LOOP_PAD, y + inner - gap, NODE_WIDTH)
        return node
      })
      const height = withSlots ? inner + LOOP_PAD / 2 : inner - GAP + LOOP_PAD + (children.length === 0 ? GAP : 0)
      nodes.push({
        id: step.id, kind: 'for_each', title: step.id, subtitle: subtitle(step, skillLabel), when: null, parent: null,
        x: 0, y, width: NODE_WIDTH + 2 * LOOP_PAD, height, problems: problems[step.id] ?? 0,
        ariaLabel: `${number}, for each ${step.id} over ${subtitle(step, skillLabel)}, ${children.length} sub-step${children.length === 1 ? '' : 's'}`,
      })
      nodes.push(...childNodes)
      order.set(step.id, children.map((sub) => sub.id))
      y += height + gap
    } else {
      const height = stepHeight(step)
      nodes.push({
        id: step.id, kind: nodeKind(step), title: step.id, subtitle: subtitle(step, skillLabel),
        when: step.when ? conditionText(step.when) : null, parent: null, x: 0, y, width: NODE_WIDTH + 2 * LOOP_PAD,
        height, problems: problems[step.id] ?? 0,
        ariaLabel: `${number}, ${KIND_TEXT[step.type] ?? step.type} step ${step.id}${step.when ? `, ${conditionText(step.when).toLowerCase()}` : ''}`,
      })
      y += height + gap
    }
    slot(null, position + 1, 0, y - gap, NODE_WIDTH + 2 * LOOP_PAD)
  })

  // One edge per source and target; dashed only when every reference behind it is a `when`.
  const pairs = new Map<string, GraphEdge>()
  for (const step of allSteps({ steps })) {
    for (const { field, reference } of stepReferences(step)) {
      const source = reference.stepId
      if (!source || !parentOf.has(source) || source === step.id) continue
      const id = `${source}->${step.id}`
      const edge = pairs.get(id)
      if (edge) edge.when = edge.when && field === 'when'
      else pairs.set(id, { id, source, target: step.id, when: field === 'when', adjacent: false, lane: 0 })
    }
  }
  let lanes = 0
  const edges = [...pairs.values()].map((edge) => {
    const siblings = order.get(parentOf.get(edge.target) ?? '') ?? []
    const next = siblings[siblings.indexOf(edge.source) + 1]
    const adjacent = parentOf.get(edge.source) === parentOf.get(edge.target) && next === edge.target
    return { ...edge, adjacent, lane: adjacent ? 0 : lanes++ % 6 }
  })

  return {
    nodes,
    edges,
    slots,
    width: NODE_WIDTH + 2 * LOOP_PAD + 24 + LANE * Math.min(lanes, 6),
    height: Math.max(withSlots ? y : y - GAP, 0),
  }
}

/**
 * The slot a dragged step lands in: the nearest one to the point it was dropped at (absolute coordinates) that it
 * may move to, or null when the drop is far from every slot.
 */
export function nearestSlot(graph: Graph, allowed: Place[], x: number, y: number): GraphSlot | null {
  const ok = new Set(allowed.map((place) => `${place.parent ?? ''}:${place.index}`))
  let best: { slot: GraphSlot; distance: number } | null = null
  for (const candidate of graph.slots) {
    if (!ok.has(`${candidate.place.parent ?? ''}:${candidate.place.index}`)) continue
    const dx = x < candidate.x ? candidate.x - x : x > candidate.x + candidate.width ? x - candidate.x - candidate.width : 0
    const distance = Math.hypot(dx, y - (candidate.y + candidate.height / 2))
    if (!best || distance < best.distance) best = { slot: candidate, distance }
  }
  return best && best.distance <= 120 ? best.slot : null
}
