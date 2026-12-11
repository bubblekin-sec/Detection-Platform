import { describe, expect, it } from 'vitest'

import type { WorkflowRun, WorkflowStep } from '../api'
import type { WorkflowDoc } from './definitions'
import { runMarks } from './runMarks'

const LOOP: WorkflowDoc = {
  slug: 'loop', name: 'Loop', inputs: [], limits: { token_budget: 1000 },
  steps: [{ id: 'each', type: 'for_each', items: '$input.ids', steps: [{ id: 'look', type: 'tool', tool: 'lookup_technique', input: {} }] }],
} as unknown as WorkflowDoc
const row = (step_id: string, item_key: string, status: WorkflowStep['status'], output: unknown = null): WorkflowStep => ({
  step_id, item_key, status, output, error: null, tokens_used: 0, model: null, reused_from: null,
  started_at: '2026-12-11T10:00:00Z', finished_at: null, trace: null,
})
const run = (status: WorkflowRun['status'], steps: WorkflowStep[]): WorkflowRun => ({
  id: 1, workflow: 'loop', workflow_name: 'Loop', workflow_version: 3, skill_versions: {}, status, input: {}, started_by: 'local',
  queued_at: '', started_at: null, finished_at: null, current_step: null, tokens_used: 0, token_budget: 1000, cancel_requested: false,
  error: null, rerun_of: null, steps,
})

describe('runMarks for a loop', () => {
  it('counts a finished loop from its output and its sub-step from its rows', () => {
    const items = Array.from({ length: 20 }, (_, index) => row('look', String(index), index < 2 ? 'failed' : 'succeeded'))
    const { marks, tones } = runMarks(
      run('partially_succeeded', [row('each', '', 'partially_succeeded', { succeeded: 18, failed: 2 }), ...items]), LOOP, null, false)
    expect(marks).toEqual({ each: 'Done with errors · 20 items, 2 failed', look: 'Failed · 2 of 20' })
    expect(tones.each).toBe('run-partial')
  })

  it('counts a loop cut short from the items that started', () => {
    const steps = [row('each', '', 'failed'), row('look', '0', 'succeeded'), row('look', '1', 'failed')]
    expect(runMarks(run('cancelled', steps), LOOP, null, false).marks.each).toBe('Failed · 2 items, 1 failed')
  })

  it('says which item a running loop is on, and marks stale results with their version', () => {
    const steps = [row('each', '', 'running'), row('look', '0', 'succeeded'), row('look', '1', 'running')]
    expect(runMarks(run('running', steps), LOOP, null, false).marks).toEqual({ each: 'Running · item 2', look: 'Running · item 2' })
    const stale = runMarks(run('running', steps), LOOP, null, true)
    expect(stale.marks.each).toBe('Running · item 2 · v3')
    expect(stale.tones.each).toBe('is-stale')
  })
})
