import { describe, expect, it } from 'vitest'

import type { StepDoc, WorkflowDoc } from './definitions'
import { changesTo, isEmpty, marksOf } from './proposal'

const tool = (id: string, extra: Partial<StepDoc> = {}): StepDoc => ({ id, type: 'tool', tool: 'x', input: {}, ...extra })
const doc = (steps: StepDoc[], extra: Partial<WorkflowDoc> = {}): WorkflowDoc => ({ slug: 'a', name: 'A', steps, ...extra })

describe('changesTo', () => {
  it('sees no change in the defaults and field order the stored form adds', () => {
    const typed = doc(
      [{ id: 'one', type: 'tool', tool: 'x' }, { id: 'each', type: 'for_each', items: '$input.l', steps: [tool('sub')] }],
      { inputs: [{ name: 'l', type: 'array' }] },
    )
    const stored = {
      format_version: 1, kind: 'workflow', name: 'A', slug: 'a', description: '', trigger: { type: 'manual' },
      inputs: [{ type: 'array', name: 'l', required: true, description: '' }], limits: { token_budget: 100000 },
      steps: [
        { input: {}, tool: 'x', type: 'tool', id: 'one' },
        { id: 'each', type: 'for_each', items: '$input.l', max_items: 50, steps: [tool('sub')] },
      ],
    } as WorkflowDoc

    expect(isEmpty(changesTo(typed, stored))).toBe(true)
  })

  it('names the steps added, removed, changed and moved, sub-steps included', () => {
    const loop = (steps: StepDoc[]): StepDoc => ({ id: 'each', type: 'for_each', items: '$input.l', steps })
    const change = changesTo(
      doc([tool('a'), tool('b'), tool('c'), loop([tool('sub')]), tool('gone')]),
      doc([tool('b'), tool('c'), tool('a'), loop([tool('sub', { tool: 'y' }), tool('new')])]),
    )

    expect(change).toEqual({ added: ['new'], removed: ['gone'], changed: ['sub'], moved: ['a'], settings: [] })
    expect(marksOf(change)).toEqual({ a: 'Moved', sub: 'Changed', new: 'Added' })
  })

  it('counts a step taken into a loop as moved', () => {
    const before = doc([tool('a'), { id: 'each', type: 'for_each', items: '$input.l', steps: [tool('sub')] }])
    const after = doc([{ id: 'each', type: 'for_each', items: '$input.l', steps: [tool('sub'), tool('a')] }])

    expect(changesTo(before, after)).toMatchObject({ added: [], removed: [], changed: [], moved: ['a'] })
  })

  it('never calls a correction no change: unknown fields, repeated ids, misplaced steps, a wrong kind', () => {
    const fixed = doc([tool('a'), tool('b')])
    const broken: unknown[] = [
      { ...fixed, timeout: 5 },
      { ...fixed, limits: { token_budget: 100000, retries: 2 } },
      { ...fixed, kind: 'flow' },
      { ...fixed, trigger: { type: 'manual', at: 'noon' } },
      doc([tool('a'), tool('b'), tool('b')]),
      doc([tool('a', { steps: [] }), tool('b')]),
    ]

    for (const document of broken) {
      expect(changesTo(document as WorkflowDoc, fixed).settings, JSON.stringify(document)).toEqual(['document structure'])
    }
  })

  it('names the settings that differ', () => {
    const change = changesTo(
      doc([tool('a')]),
      doc([tool('a')], { description: 'New.', trigger: { type: 'schedule', daily_at: '07:00' }, limits: { token_budget: 5 } }),
    )

    expect(change.settings).toEqual(['description', 'trigger', 'token budget'])
  })
})
