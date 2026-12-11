import { describe, expect, it } from 'vitest'

// A copy of the seeded definition (api/app/workflows/seed/), so the UI tests stay inside the UI project.
import seed from './fixtures/article-coverage.workflow.json?raw'
import { conditionText, describePath, parseReference, skippedText, splitError, type WorkflowDoc } from './definitions'
import { graphOf, nearestSlot, TRIGGER_NODE } from './graph'
import { lineColumn, locate, scanJson } from './jsonLocate'

const coverage = JSON.parse(seed) as WorkflowDoc
const pretty = JSON.stringify(coverage, null, 2)

describe('references and conditions', () => {
  it('reads references the way the engine does', () => {
    expect(parseReference('$steps.judge.output.verdict')).toEqual({ root: 'steps', stepId: 'judge', path: ['verdict'] })
    expect(parseReference('$input.article_id')).toEqual({ root: 'input', stepId: null, path: ['article_id'] })
    expect(parseReference('$item')).toEqual({ root: 'item', stepId: null, path: [] })
    expect(parseReference('$$5')).toBeNull()
    expect(parseReference('plain')).toBeNull()
    expect(parseReference('$steps.judge')).toBeNull()
  })

  it('puts conditions in words', () => {
    expect(conditionText({ value: '$steps.existing.output.needed', in: [true] })).toBe('Only when existing.output.needed is true')
    expect(conditionText({ value: '$item.verdict', not_in: ['covered', 'not_assessed'] })).toBe(
      'Only when item.verdict is none of covered, not_assessed',
    )
  })

  it('says why a run skipped a step, keeping apart values that differ only by type', () => {
    const needed = '$steps.existing.output.needed'
    expect(skippedText({ reference: needed, compared: false }, { value: needed, in: [true] })).toBe(
      'Skipped: existing.output.needed was false; it runs only when it is true.',
    )
    expect(skippedText({ reference: needed, compared: 'true' }, { value: needed, in: [true] })).toBe(
      'Skipped: existing.output.needed was "true"; it runs only when it is true.',
    )
    expect(skippedText({ reference: '$item.vip', compared: null }, { value: '$item.vip', not_in: [null, 'x'] })).toBe(
      'Skipped: item.vip was not given; it runs only when it is none of null, x.',
    )
    expect(skippedText({ reference: '$item.text', compared: 'a'.repeat(900) }, undefined)).toHaveLength(225) // 200 characters of the value, then …
  })

  it('names error paths by step id', () => {
    expect(describePath(coverage, 'steps.4.steps.1.input.candidates')).toBe('assess › judge › input.candidates')
    expect(describePath(coverage, 'limits.token_budget')).toBe('limits.token_budget')
    expect(describePath(coverage, 'steps.99.input')).toBe('steps.99.input')
    expect(splitError('steps.0.input.text: expected string, got integer')).toEqual({
      path: 'steps.0.input.text',
      message: 'expected string, got integer',
    })
    expect(splitError("Version 1 of 'x' no longer fits")).toEqual({ path: null, message: "Version 1 of 'x' no longer fits" })
  })
})

describe('locating JSON paths', () => {
  it('finds the line of a nested key and falls back to the nearest existing parent', () => {
    const scan = scanJson(pretty)
    expect(scan.error).toBeNull()
    const judge = locate(scan, 'steps.4.steps.1.input.candidates')!
    expect(judge.exact).toBe(true)
    const line = pretty.split('\n')[lineColumn(pretty, judge.span.start).line - 1]
    expect(line.trim()).toBe('"candidates": "$steps.candidates.output.candidates"')

    const missing = locate(scan, 'steps.4.steps.1.input.nope')!
    expect(missing.exact).toBe(false)
    expect(pretty.slice(missing.span.start).startsWith('"input"')).toBe(true)
  })

  it('reports the first syntax error with its position', () => {
    const text = '{\n  "name": "x",\n  "steps": [1, 2,]\n}'
    const { error } = scanJson(text)
    expect(error?.message).toBe('expected a value')
    expect(lineColumn(text, error!.offset)).toEqual({ line: 3, column: 18 })
    expect(scanJson('{"a": 1').error?.message).toBe('unexpected end of text, expected , or }')
    expect(scanJson('{"a\\u00e9": "line\\nbreak"}').spans.has('aé')).toBe(true)
    expect(scanJson('{"a": 1} x').error?.message).toBe('unexpected text after the end of the document')
  })
})

describe('the workflow graph', () => {
  const graph = graphOf(coverage)
  const node = (id: string) => graph.nodes.find((candidate) => candidate.id === id)!
  const edge = (source: string, target: string) => graph.edges.find((e) => e.source === source && e.target === target)

  it('has the trigger, the top-level steps in order and each loop holding its sub-steps', () => {
    expect(graph.nodes.filter((n) => n.parent === null).map((n) => n.id)).toEqual([
      TRIGGER_NODE, 'article', 'extract', 'quotes', 'techniques', 'assess', 'report', 'drafts',
    ])
    expect(graph.nodes.filter((n) => n.parent === 'assess').map((n) => n.id)).toEqual(['candidates', 'judge'])
    expect(graph.nodes.filter((n) => n.parent === 'drafts').map((n) => n.id)).toEqual(['existing', 'write', 'check', 'fix', 'save'])
    expect(node('assess').subtitle).toBe('for each item in techniques.output.items · up to 40')
    expect(node('write').when).toBe('Only when existing.output.needed is true')
    expect(node('judge').kind).toBe('skill')
    // parents come before their children, as @xyflow/react requires
    expect(graph.nodes.findIndex((n) => n.id === 'drafts')).toBeLessThan(graph.nodes.findIndex((n) => n.id === 'existing'))
  })

  it('draws $steps references as edges, straight between neighbours and dashed for conditions', () => {
    expect(edge('article', 'extract')).toMatchObject({ adjacent: true, when: false })
    expect(edge('article', 'quotes')).toMatchObject({ adjacent: false, when: false })
    expect(edge('techniques', 'assess')).toMatchObject({ adjacent: true }) // the loop's items
    expect(edge('existing', 'write')).toMatchObject({ adjacent: true, when: true })
    expect(edge('check', 'fix')).toMatchObject({ adjacent: true, when: false }) // its condition and its errors input
    expect(edge('existing', 'save')).toMatchObject({ adjacent: false, when: true })
    expect(graph.edges.some((e) => e.source === TRIGGER_NODE)).toBe(false) // $input and $item are not edges
    expect(graph.edges.filter((e) => e.source === 'write' && e.target === 'fix')).toHaveLength(1)
  })

  it('marks steps with problems and survives a half-written document', () => {
    expect(graphOf(coverage, { problems: { judge: 2 } }).nodes.find((n) => n.id === 'judge')!.problems).toBe(2)
    expect(graphOf({ steps: [{ id: 'a', type: 'tool', input: { x: '$steps.missing.output' } }] }).edges).toEqual([])
    expect(graphOf({}).nodes.map((n) => n.id)).toEqual([TRIGGER_NODE])
  })

  it('starts with the trigger and its run input, and names each step by kind with what its tool touches', () => {
    const access = { request_review: 'asks_person', hunt_host: 'reads_tenant', get_article: 'reads_platform' } as const
    const doc: WorkflowDoc = {
      trigger: { type: 'new_article', input: 'article_id' },
      inputs: [{ name: 'article_id', type: 'integer' }, { name: 'note', type: 'string', required: false }],
      steps: [
        { id: 'read', type: 'tool', tool: 'get_article', input: {} },
        { id: 'hunt', type: 'tool', tool: 'hunt_host', input: {}, when: { value: '$steps.read.output.priority', in: ['high'] } },
        { id: 'ask', type: 'tool', tool: 'request_review', input: {} },
      ],
    }
    const drawn = graphOf(doc, { toolAccess: (name) => access[name as keyof typeof access] })
    const byId = (id: string) => drawn.nodes.find((n) => n.id === id)!
    expect(byId(TRIGGER_NODE)).toMatchObject({
      kind: 'trigger', title: 'New article', subtitle: 'Each one past the priority gate',
      rows: ['article_id: integer · from the article', 'note: string (optional)'],
      ariaLabel: 'Trigger: new article, each one past the priority gate. Run input: article_id, integer; note, string, optional.',
    })
    expect(byId('read')).toMatchObject({ kind: 'tool', note: null }) // reading the platform isn't noted on the card
    expect(byId('hunt')).toMatchObject({ kind: 'tool', note: 'Reads the tenant', when: 'Only when read.output.priority is high' })
    expect(byId('hunt').height).toBeGreaterThan(byId('read').height) // room for the note and the condition's pill
    expect(byId('ask')).toMatchObject({ kind: 'approval', note: null })
    expect(byId('ask').ariaLabel).toBe('Step 3 of 3, Approval step ask')

    const scheduled = graphOf({ trigger: { type: 'schedule', daily_at: ['17:00', '09:00'], days: ['mon', 'tue', 'wed', 'thu', 'fri'] } })
    expect(scheduled.nodes[0]).toMatchObject({ title: 'Schedule', subtitle: 'On weekdays at 09:00 and 17:00 UTC', rows: ['No run input'] })
    expect(graphOf({}).nodes[0]).toMatchObject({ title: 'Manual', subtitle: 'Someone starts it' })
  })

  it('leaves a slot between steps on the canvas, none overlapping a step, and finds the slot a drop lands in', () => {
    const editing = graphOf(coverage, { slots: true })
    expect(graph.slots).toEqual([])
    const top = editing.nodes.filter((n) => n.parent === null)
    expect(editing.slots.filter((s) => s.place.parent === null)).toHaveLength(8) // before the first, after each of 7
    expect(editing.slots.filter((s) => s.place.parent === 'assess').map((s) => s.label)).toEqual([
      'inside assess, first', 'inside assess, after candidates', 'inside assess, after judge',
    ])
    const absolute = (n: (typeof editing.nodes)[number]) => {
      const parent = n.parent ? editing.nodes.find((p) => p.id === n.parent)! : null
      return { top: n.y + (parent?.y ?? 0), bottom: n.y + n.height + (parent?.y ?? 0), loop: n.kind === 'for_each' }
    }
    for (const slot of editing.slots) {
      for (const n of editing.nodes.filter((candidate) => candidate.kind !== 'for_each' || slot.place.parent !== candidate.id)) {
        const box = absolute(n)
        expect(slot.y + slot.height <= box.top || slot.y >= box.bottom, `${slot.label} overlaps ${n.id}`).toBe(true)
      }
    }
    expect(editing.height).toBeGreaterThanOrEqual(top.at(-1)!.y + top.at(-1)!.height + 40)

    const afterJudge = editing.slots.find((s) => s.label === 'inside assess, after judge')!
    const all = editing.slots.map((s) => s.place)
    expect(nearestSlot(editing, all, afterJudge.x + 20, afterJudge.y + 5)?.label).toBe('inside assess, after judge')
    expect(nearestSlot(editing, all.filter((p) => p.parent === null), afterJudge.x + 20, afterJudge.y + 5)?.place.parent).toBeNull()
    expect(nearestSlot(editing, all, 5000, 5000)).toBeNull()

    // Dropped where it started (or clicked with a pixel of movement), a step's own slots win over the loop's last one.
    const report = editing.nodes.find((n) => n.id === 'report')!
    const own = [{ parent: null, index: 5 }, { parent: null, index: 6 }]
    expect(own).toContainEqual(nearestSlot(editing, all, report.x + report.width / 2, report.y + report.height / 2 + 2)?.place)
    expect(own).toContainEqual(nearestSlot(editing, all, report.x + report.width / 2, report.y + report.height / 2 - 2)?.place)
  })
})
