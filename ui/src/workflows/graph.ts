/**
 * A workflow document as a read-only graph: one top-to-bottom column in execution order, at a fixed scale. Each
 * for_each is a container holding its sub-steps. Only `$steps` references become edges (`$input` and `$item` are
 * listed in the step panel instead, so they don't tangle the column); edges between neighbours run straight down and
 * longer ones loop round in lanes to the right. Pure: WorkflowGraph.tsx draws it with @xyflow/react.
 */

import { allSteps, conditionText, KIND_TEXT, skillOf, stepReferences, type StepDoc, type WorkflowDoc } from './definitions'

export const NODE_WIDTH = 240
const LOOP_PAD = 14
const LOOP_HEADER = 52
const GAP = 28
const STEP_HEIGHT = 70
const WHEN_HEIGHT = 20
const INPUT_ROW = 20
const LANE = 12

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

export interface Graph {
  nodes: GraphNode[]
  edges: GraphEdge[]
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
  options: { problems?: Record<string, number>; skillLabel?: (slug: string) => string } = {},
): Graph {
  const problems = options.problems ?? {}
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
    y += height + GAP
  }

  steps.forEach((step, position) => {
    const number = `Step ${position + 1} of ${total}`
    order.get('')!.push(step.id)
    parentOf.set(step.id, null)
    if (step.type === 'for_each') {
      const children = (step.steps ?? []).filter((sub) => sub && typeof sub.id === 'string')
      let inner = LOOP_HEADER
      const childNodes = children.map((sub) => {
        parentOf.set(sub.id, step.id)
        const node: GraphNode = {
          id: sub.id, kind: nodeKind(sub), title: sub.id, subtitle: subtitle(sub, skillLabel),
          when: sub.when ? conditionText(sub.when) : null, parent: step.id, x: LOOP_PAD, y: inner, width: NODE_WIDTH,
          height: stepHeight(sub), problems: problems[sub.id] ?? 0,
          ariaLabel: `${KIND_TEXT[sub.type] ?? sub.type} step ${sub.id} in ${step.id}${sub.when ? `, ${conditionText(sub.when).toLowerCase()}` : ''}`,
        }
        inner += node.height + GAP
        return node
      })
      const height = inner - GAP + LOOP_PAD + (children.length === 0 ? GAP : 0)
      nodes.push({
        id: step.id, kind: 'for_each', title: step.id, subtitle: subtitle(step, skillLabel), when: null, parent: null,
        x: 0, y, width: NODE_WIDTH + 2 * LOOP_PAD, height, problems: problems[step.id] ?? 0,
        ariaLabel: `${number}, for each ${step.id} over ${subtitle(step, skillLabel)}, ${children.length} sub-step${children.length === 1 ? '' : 's'}`,
      })
      nodes.push(...childNodes)
      order.set(step.id, children.map((sub) => sub.id))
      y += height + GAP
    } else {
      const height = stepHeight(step)
      nodes.push({
        id: step.id, kind: nodeKind(step), title: step.id, subtitle: subtitle(step, skillLabel),
        when: step.when ? conditionText(step.when) : null, parent: null, x: 0, y, width: NODE_WIDTH + 2 * LOOP_PAD,
        height, problems: problems[step.id] ?? 0,
        ariaLabel: `${number}, ${KIND_TEXT[step.type] ?? step.type} step ${step.id}${step.when ? `, ${conditionText(step.when).toLowerCase()}` : ''}`,
      })
      y += height + GAP
    }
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
    width: NODE_WIDTH + 2 * LOOP_PAD + 24 + LANE * Math.min(lanes, 6),
    height: Math.max(y - GAP, 0),
  }
}
