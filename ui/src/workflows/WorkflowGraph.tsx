/**
 * The workflow graph (graph.ts) drawn with @xyflow/react: the only file that imports it, loaded lazily so other pages
 * don't carry it. Fixed scale, no pan or zoom: the page scrolls. Nodes are focusable in execution order; Enter or a
 * click selects one, and the page shows the selected step's details.
 *
 * With `editing` it is the editor's canvas: an insertion slot (a button) between steps and inside each for_each, and
 * steps that can be dragged onto a slot (Alt+Up and Alt+Down move the focused step). Nodes never keep a free position:
 * a drop is turned into a move in the document, and the layout follows the new order.
 */

import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { Handle, Position, ReactFlow, type Edge, type Node, type NodeProps, type OnNodesChange } from '@xyflow/react'
import '@xyflow/react/dist/base.css'

import type { Place } from './canvasEdit'
import type { WorkflowDoc } from './definitions'
import type { ToolAccess } from '../api'
import { graphOf, KIND_LABEL, nearestSlot, TRIGGER_NODE, type GraphNode, type GraphSlot } from './graph'

type StepNodeType = Node<{ node: GraphNode; mark?: string; tone?: string }, 'step'>
type SlotNodeType = Node<{ slot: GraphSlot; active: boolean; onAdd: (place: Place) => void }, 'slot'>
type CanvasNode = StepNodeType | SlotNodeType

export interface Editing {
  onAdd: (place: Place) => void // a slot was chosen: offer the steps to add there
  onMove: (id: string, slot: Place) => void // a step was dropped on a slot, or moved with Alt+Up / Alt+Down
  onNudge: (id: string, direction: -1 | 1) => void // Alt+Up / Alt+Down on a focused step
  movesFor: (id: string) => Place[] // the slots a step may move to
  ownSlots: (id: string) => Place[] // the slots either side of it: a drop there leaves it where it is
  adding: Place | null // the slot whose Add step chooser is open
}

function StepNode({ data }: NodeProps<StepNodeType>) {
  const { node, mark, tone } = data
  const classes = ['step-node', `step-node-${node.kind}`]
  if (tone) classes.push(tone) // a run's status: its word is the mark, the tone a second cue
  else if (mark) classes.push('is-marked')
  if (node.problems > 0) classes.push('has-problems')
  return (
    <div className="step-frame">
      <Handle type="target" position={Position.Top} id="top" className="step-handle" isConnectable={false} />
      <Handle type="target" position={Position.Right} id="right-in" className="step-handle" isConnectable={false} />
      {node.when && (
        <div className="step-gate" title={node.when}>
          {node.when}
        </div>
      )}
      <div className={classes.join(' ')}>
        <div className="step-node-head">
          <span className="step-node-kind">{KIND_LABEL[node.kind]}</span>
          <span className="step-node-id">{node.title}</span>
          {mark && <span className="step-node-mark">{mark}</span>}
        </div>
        <div className="step-node-sub">{node.subtitle}</div>
        {node.note && <div className="step-node-note">{node.note}</div>}
        {node.rows.length > 0 && (
          <ul className="step-node-rows">
            {node.rows.map((row) => (
              <li key={row} className="step-node-row">
                {row}
              </li>
            ))}
          </ul>
        )}
        {node.problems > 0 && (
          <div className="step-node-problems">
            {node.problems} problem{node.problems === 1 ? '' : 's'}
          </div>
        )}
      </div>
      <Handle type="source" position={Position.Bottom} id="bottom" className="step-handle" isConnectable={false} />
      <Handle type="source" position={Position.Right} id="right-out" className="step-handle" isConnectable={false} />
    </div>
  )
}

function SlotNode({ data }: NodeProps<SlotNodeType>) {
  const { slot, active, onAdd } = data
  return (
    <button
      type="button"
      className={`canvas-slot${active ? ' is-active' : ''}`}
      aria-label={`Add a step ${slot.label}`}
      data-slot={key(slot.place)}
      aria-expanded={active}
      onClick={() => onAdd(slot.place)}
    >
      <span aria-hidden="true">+</span>
    </button>
  )
}

const NODE_TYPES = { step: StepNode, slot: SlotNode }

// React Flow's default node description offers delete and arrow-key moves, which these graphs don't do.
const DESCRIPTIONS = {
  'node.a11yDescription.default': "Press Enter or Space to show this step's details, Escape to clear.",
  'node.a11yDescription.keyboardDisabled': "Press Enter or Space to show this step's details, Escape to clear.",
}
const EDITING_DESCRIPTIONS = {
  'node.a11yDescription.default': 'Press Enter or Space to edit this step, Escape to clear. Alt+Up and Alt+Down move it.',
  'node.a11yDescription.keyboardDisabled': 'Press Enter or Space to edit this step, Escape to clear. Alt+Up and Alt+Down move it.',
}

const key = (place: Place) => `${place.parent ?? ''}:${place.index}`

export default function WorkflowGraph({
  document,
  selected,
  onSelect,
  problems,
  skillLabel,
  toolAccess,
  editing,
  marks,
  markTones,
}: {
  document: WorkflowDoc
  selected: string | null
  onSelect: (stepId: string | null) => void
  problems?: Record<string, number>
  skillLabel?: (slug: string) => string
  toolAccess?: (tool: string) => ToolAccess | null | undefined
  editing?: Editing
  marks?: Record<string, string> // a word on each step a preview points out ("Added"), or its status in a run
  markTones?: Record<string, string> // classes for a run's marks (`run-failed is-stale`), in place of `is-marked`
}) {
  const [drag, setDrag] = useState<{ id: string; x: number; y: number } | null>(null)
  const refocus = useRef<string | null>(null) // a step moved from the keyboard: focus it again where it lands
  useEffect(() => {
    if (!refocus.current) return
    globalThis.document.querySelector<HTMLElement>(`.react-flow__node[data-id="${CSS.escape(refocus.current)}"]`)?.focus()
    refocus.current = null
  })
  const graph = graphOf(document, { problems, skillLabel, toolAccess, slots: editing !== undefined })
  const byId = new Map(graph.nodes.map((node) => [node.id, node]))
  const touching = new Set(
    selected ? graph.edges.filter((e) => e.source === selected || e.target === selected).map((e) => e.id) : [],
  )
  const markOf = (id: string) => (marks && Object.hasOwn(marks, id) ? marks[id] : undefined) // `constructor` is a valid step id
  const dropTargets = new Set(drag && editing ? editing.movesFor(drag.id).map(key) : [])
  const steps: (StepNodeType & { top: number })[] = graph.nodes.map((node) => ({
    id: node.id,
    type: 'step',
    position: drag?.id === node.id ? { x: drag.x, y: drag.y } : { x: node.x, y: node.y },
    parentId: node.parent ?? undefined,
    extent: node.parent && !editing ? 'parent' : undefined,
    width: node.width,
    height: node.height,
    style: { width: node.width, height: node.height },
    data: { node, mark: markOf(node.id), tone: markTones && Object.hasOwn(markTones, node.id) ? markTones[node.id] : undefined },
    selected: node.id === selected,
    selectable: true,
    className: node.kind === 'trigger' ? 'is-trigger' : undefined, // chosen, never dragged
    draggable: editing !== undefined && node.kind !== 'trigger',
    zIndex: drag?.id === node.id ? 10 : undefined,
    ariaLabel: markOf(node.id) ? `${markOf(node.id)}. ${node.ariaLabel}` : node.ariaLabel,
    top: node.y + (node.parent ? (byId.get(node.parent)?.y ?? 0) : 0),
  }))
  const slots: (SlotNodeType & { top: number })[] = editing
    ? graph.slots.map((slot) => ({
        id: slot.id,
        type: 'slot',
        position: { x: slot.x, y: slot.y },
        width: slot.width,
        height: slot.height,
        // Not selectable or draggable, so React Flow would turn its pointer events off; the button inside needs them.
        style: { width: slot.width, height: slot.height, pointerEvents: 'all' },
        data: { slot, active: editing.adding !== null && key(editing.adding) === key(slot.place), onAdd: editing.onAdd },
        className: dropTargets.has(key(slot.place)) ? 'is-drop-target' : undefined,
        selectable: false,
        draggable: false,
        focusable: false, // the button inside is in the tab order
        zIndex: 5,
        top: slot.y,
      }))
    : []
  // Document order is tab order: by position down the column (a loop starts above its sub-steps and slots).
  const nodes: CanvasNode[] = [...steps, ...slots]
    .sort((a, b) => a.top - b.top || (a.type === 'step' ? -1 : 1))
    .map(({ top: _top, ...node }) => node as CanvasNode)
  const edges: Edge[] = graph.edges.map((edge) => ({
    id: edge.id,
    source: edge.source,
    target: edge.target,
    type: edge.adjacent ? 'straight' : 'smoothstep',
    sourceHandle: edge.adjacent ? 'bottom' : 'right-out',
    targetHandle: edge.adjacent ? 'top' : 'right-in',
    pathOptions: edge.adjacent ? undefined : { offset: 16 + 12 * edge.lane, borderRadius: 6 },
    className: [
      'step-edge',
      selected && selected !== TRIGGER_NODE ? (touching.has(edge.id) ? 'is-touching' : 'is-dimmed') : '', // no edge meets the trigger
    ].join(' '),
    focusable: false,
    selectable: false,
  }))

  // Selection is held by the page: a click or Enter on a node arrives here as a select change, Escape (or a click on
  // the background) as deselects only. A drag shows the step following the pointer; only a pointer drag moves it
  // (React Flow's own arrow-key nudges are ignored).
  const changed: OnNodesChange<CanvasNode> = (changes) => {
    const selects = changes.getByType('select')
    const picked = selects.find((change) => change.selected)
    if (picked) onSelect(picked.id)
    else if (selects.length > 0) onSelect(null)
    for (const change of changes.getByType('position')) {
      if (change.dragging && change.position) setDrag({ id: change.id, ...change.position })
    }
  }

  function dropped(id: string, x: number, y: number) {
    setDrag(null)
    const node = byId.get(id)
    if (!editing || !node) return
    const parent = node.parent ? byId.get(node.parent) : undefined
    // Its own slots count as candidates, so a drop near where it started (or a click that moved a pixel) moves nothing.
    const own = editing.ownSlots(id)
    const slot = nearestSlot(graph, [...editing.movesFor(id), ...own], x + (parent?.x ?? 0) + node.width / 2, y + (parent?.y ?? 0) + node.height / 2)
    if (slot && !own.some((place) => key(place) === key(slot.place))) editing.onMove(id, slot.place)
  }

  // Alt+Up / Alt+Down on a focused step: one place up or down the column.
  function keyed(event: KeyboardEvent) {
    if (!editing || !event.altKey || (event.key !== 'ArrowUp' && event.key !== 'ArrowDown')) return
    const id = (event.target as HTMLElement).closest('.react-flow__node')?.getAttribute('data-id')
    if (!id || id === TRIGGER_NODE || !byId.has(id)) return
    event.preventDefault()
    event.stopPropagation()
    refocus.current = id
    editing.onNudge(id, event.key === 'ArrowUp' ? -1 : 1)
  }

  // A fixed width inside a scrolling box: the lanes on the right are never cut off (there is no pan).
  return (
    <div className="workflow-graph-scroll">
      <div
        className={`workflow-graph${editing ? ' is-editing' : ''}${drag ? ' is-dragging' : ''}`}
        style={{ height: graph.height + 32, width: graph.width + 32 }}
        onKeyDownCapture={keyed}
      >
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={NODE_TYPES}
          onNodesChange={changed}
          onNodeDragStop={(_event, node) => dropped(node.id, node.position.x, node.position.y)}
          defaultViewport={{ x: 16, y: 16, zoom: 1 }}
          nodesDraggable={editing !== undefined}
          nodeDragThreshold={5}
          nodesConnectable={false}
          nodesFocusable
          edgesFocusable={false}
          elementsSelectable
          panOnDrag={false}
          panOnScroll={false}
          zoomOnScroll={false}
          zoomOnPinch={false}
          zoomOnDoubleClick={false}
          preventScrolling={false}
          deleteKeyCode={null}
          ariaLabelConfig={editing ? EDITING_DESCRIPTIONS : DESCRIPTIONS}
          aria-label={`Graph of ${document.name ?? 'the workflow'}`}
        />
      </div>
    </div>
  )
}
