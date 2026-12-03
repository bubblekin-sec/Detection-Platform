/**
 * The read-only workflow graph (graph.ts) drawn with @xyflow/react: the only file that imports it, loaded lazily so
 * other pages don't carry it. Fixed scale, no pan or zoom: the page scrolls. Nodes are focusable in execution order;
 * Enter or a click selects one, and the page shows the selected step's details.
 */

import { Handle, Position, ReactFlow, type Edge, type Node, type NodeProps, type OnNodesChange } from '@xyflow/react'
import '@xyflow/react/dist/base.css'

import type { WorkflowDoc } from './definitions'
import { graphOf, type GraphNode } from './graph'

type StepNodeType = Node<{ node: GraphNode }, 'step'>

const KIND_LABEL: Record<GraphNode['kind'], string> = { input: 'Input', tool: 'Tool', skill: 'Skill', agent: 'Agent', for_each: 'For each' }

function StepNode({ data }: NodeProps<StepNodeType>) {
  const { node } = data
  const classes = ['step-node', `step-node-${node.kind}`]
  if (node.when) classes.push('is-conditional')
  if (node.problems > 0) classes.push('has-problems')
  return (
    <div className={classes.join(' ')}>
      <Handle type="target" position={Position.Top} id="top" className="step-handle" isConnectable={false} />
      <Handle type="target" position={Position.Right} id="right-in" className="step-handle" isConnectable={false} />
      <div className="step-node-head">
        <span className="step-node-kind">{KIND_LABEL[node.kind]}</span>
        {node.kind !== 'input' && <span className="step-node-id">{node.title}</span>}
      </div>
      <div className="step-node-sub">{node.subtitle}</div>
      {node.when && <div className="step-node-when">{node.when}</div>}
      {node.problems > 0 && (
        <div className="step-node-problems">
          {node.problems} problem{node.problems === 1 ? '' : 's'}
        </div>
      )}
      <Handle type="source" position={Position.Bottom} id="bottom" className="step-handle" isConnectable={false} />
      <Handle type="source" position={Position.Right} id="right-out" className="step-handle" isConnectable={false} />
    </div>
  )
}

const NODE_TYPES = { step: StepNode }

// React Flow's default node description offers delete and move, which this read-only graph doesn't do.
const DESCRIPTIONS = {
  'node.a11yDescription.default': "Press Enter or Space to show this step's details, Escape to clear.",
  'node.a11yDescription.keyboardDisabled': "Press Enter or Space to show this step's details, Escape to clear.",
}

export default function WorkflowGraph({
  document,
  selected,
  onSelect,
  problems,
  skillLabel,
}: {
  document: WorkflowDoc
  selected: string | null
  onSelect: (stepId: string | null) => void
  problems?: Record<string, number>
  skillLabel?: (slug: string) => string
}) {
  const graph = graphOf(document, { problems, skillLabel })
  const touching = new Set(
    selected ? graph.edges.filter((e) => e.source === selected || e.target === selected).map((e) => e.id) : [],
  )
  const nodes: StepNodeType[] = graph.nodes.map((node) => ({
    id: node.id,
    type: 'step',
    position: { x: node.x, y: node.y },
    parentId: node.parent ?? undefined,
    extent: node.parent ? 'parent' : undefined,
    width: node.width,
    height: node.height,
    style: { width: node.width, height: node.height },
    data: { node },
    selected: node.id === selected,
    selectable: node.kind !== 'input',
    ariaLabel: node.ariaLabel,
  }))
  const edges: Edge[] = graph.edges.map((edge) => ({
    id: edge.id,
    source: edge.source,
    target: edge.target,
    type: edge.adjacent ? 'straight' : 'smoothstep',
    sourceHandle: edge.adjacent ? 'bottom' : 'right-out',
    targetHandle: edge.adjacent ? 'top' : 'right-in',
    pathOptions: edge.adjacent ? undefined : { offset: 16 + 12 * edge.lane, borderRadius: 6 },
    label: edge.when ? 'when' : undefined,
    className: [
      'step-edge',
      edge.when ? 'is-when' : '',
      selected ? (touching.has(edge.id) ? 'is-touching' : 'is-dimmed') : '',
    ].join(' '),
    focusable: false,
    selectable: false,
  }))

  // Selection is held by the page: a click or Enter on a node arrives here as a select change, Escape (or a click on
  // the background) as deselects only.
  const changed: OnNodesChange<StepNodeType> = (changes) => {
    const selects = changes.getByType('select')
    const picked = selects.find((change) => change.selected)
    if (picked) onSelect(picked.id)
    else if (selects.length > 0) onSelect(null)
  }

  // A fixed width inside a scrolling box: the lanes on the right are never cut off (there is no pan).
  return (
    <div className="workflow-graph-scroll">
      <div className="workflow-graph" style={{ height: graph.height + 32, width: graph.width + 32 }}>
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={NODE_TYPES}
          onNodesChange={changed}
          defaultViewport={{ x: 16, y: 16, zoom: 1 }}
          nodesDraggable={false}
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
          ariaLabelConfig={DESCRIPTIONS}
          aria-label={`Graph of ${document.name ?? 'the workflow'}`}
        />
      </div>
    </div>
  )
}
