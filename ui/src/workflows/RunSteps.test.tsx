import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it } from 'vitest'

import { App } from '../App'
import type { WorkflowRun, WorkflowStep, WorkflowStepInput } from '../api'
import { fakeApi } from '../test/fakeApi'

afterEach(() => window.history.pushState(null, '', '/'))

function step(step_id: string, output: unknown, extra: Partial<WorkflowStep> = {}): WorkflowStep {
  return {
    step_id, item_key: '', status: 'succeeded', output, error: null, tokens_used: 0, model: null, reused_from: null,
    started_at: '2026-12-11T10:00:00Z', finished_at: '2026-12-11T10:00:02Z', trace: null, ...extra,
  }
}

const run: WorkflowRun = {
  id: 70, workflow: 'endpoint-investigation', workflow_name: 'Endpoint investigation', workflow_version: 2,
  skill_versions: { investigate: 1, 'write-up': 1 }, status: 'succeeded', input: { device_name: 'WS-014' }, started_by: 'local',
  queued_at: '2026-12-11T10:00:00Z', started_at: '2026-12-11T10:00:00Z', finished_at: '2026-12-11T10:01:00Z', current_step: null,
  tokens_used: 900, token_budget: 50000, cancel_requested: false, error: null, rerun_of: null,
  steps: [
    step('collect', { rows: [{ host: 'WS-014' }] }),
    step('lookups', { items: [], succeeded: 1, failed: 1 }, { status: 'partially_succeeded' }),
    step('look', { verdict: 'clean' }, { item_key: '0', tokens_used: 40, model: 'claude-haiku-5-5' }),
    step('look', null, { item_key: '1', status: 'failed', error: 'not a public address' }),
    step('assess', { risk: 'elevated', findings: 'Encoded PowerShell from Word.' }, {
      trace: { turns: 2, stop: 'answered', calls: [
        { turn: 1, tool: 'catalog_candidates', input: { techniques: ['T1059.001'] }, status: 'ok', output: { note: 'two rules watch this' } },
      ] },
    }),
    step('write_up', null, { status: 'skipped' }),
  ],
}

const document = {
  steps: [
    { id: 'collect', type: 'tool', tool: 'process_events', input: { device: '$input.device_name' } },
    { id: 'lookups', type: 'for_each', items: '$steps.collect.output.rows', steps: [{ id: 'look', type: 'tool', tool: 'lookup', input: { value: '$item' } }] },
    { id: 'assess', type: 'agent', skill: 'investigate', input: { rows: '$steps.collect.output.rows' } },
    { id: 'write_up', type: 'skill', skill: 'write-up', input: {}, when: { value: '$steps.assess.output.risk', in: ['low'] } },
  ],
}

const given = (step_id: string, extra: Partial<WorkflowStepInput>) => () => ({
  status: 200,
  body: { step_id, item_key: '', type: 'tool', input: {}, in_loop: false, item: null, when: null, error: null, ...extra },
})

function openRun(routes: Parameters<typeof fakeApi>[0] = {}, shown: () => WorkflowRun = () => run, pinned: unknown = document) {
  const api = fakeApi({
    'GET /api/rules/counts': () => ({ status: 200, body: { pending_review: 0, approved: 0, rejected: 0 } }),
    'GET /api/workflow-runs/70': () => ({ status: 200, body: shown() }),
    'GET /api/workflows/endpoint-investigation/versions/2': () => ({ status: 200, body: {
      slug: 'endpoint-investigation', name: 'Endpoint investigation', version: 2, author: 'local', created_at: '2026-12-11T09:00:00Z', document: pinned } }),
    'GET /api/workflow-runs/70/steps/write_up/input': given('write_up', {
      type: 'skill', input: null, when: { reference: '$steps.assess.output.risk', compared: 'elevated', held: false } }),
    ...routes,
  })
  window.history.pushState(null, '', '/workflow-runs/70')
  render(<App />)
  return api
}

/** The row of a top-level step, by its id. */
const row = async (id: string) => (await screen.findByText(id, { selector: '.run-step-name code' })).closest('li')!

describe('Run steps', () => {
  it('shows what a step was given only when asked, and its output', async () => {
    const api = openRun({ 'GET /api/workflow-runs/70/steps/collect/input': given('collect', {
      input: { device: 'WS-014' }, when: { reference: '$input.device_name', compared: 'WS-014', held: true } }) })
    const user = userEvent.setup()
    const collect = await row('collect')
    expect(api.calls.some(({ route }) => route.includes('/steps/collect/'))).toBe(false)

    await user.click(within(collect).getByText('Show input'))

    expect(await within(collect).findByText('Device')).toBeInTheDocument()
    expect(within(collect).getByText('WS-014')).toBeInTheDocument()
    expect(within(collect).getByText('Its condition held: input.device_name was WS-014.')).toBeInTheDocument()
    expect(within(collect).getByText(/^As wired/)).toBeInTheDocument()
    await user.click(within(collect).getByText('Show output'))
    expect(within(collect).getByRole('table', { name: 'Rows' })).toHaveTextContent('WS-014')
  })

  it('says when an input could not be loaded or worked out', async () => {
    openRun({
      'GET /api/workflow-runs/70/steps/collect/input': () => ({ status: 404, body: { detail: { errors: ["'collect' did not start in this run."] } } }),
      'GET /api/workflow-runs/70/steps/assess/input': given('assess', { input: null, error: "'$input.nope' is not an input" }),
    })
    const user = userEvent.setup()
    const collect = await row('collect')
    await user.click(within(collect).getByText('Show input'))
    expect(await within(collect).findByText(/Could not load the input: 'collect' did not start/)).toBeInTheDocument()
    const assess = await row('assess')
    await user.click(within(assess).getByText('Show input'))
    expect(await within(assess).findByText(/could not be worked out: '\$input\.nope'/)).toBeInTheDocument()
  })

  it('says what a skipped step’s condition compared, and shows the last step that ran as the result', async () => {
    openRun()

    const skipped = await row('write_up')
    expect(await within(skipped).findByText('Skipped: assess.output.risk was elevated; it runs only when it is low.')).toBeInTheDocument()
    expect(within(skipped).queryByText('Show input')).not.toBeInTheDocument() // it was given none
    const result = await screen.findByRole('region', { name: 'Result' })
    expect(result).toHaveTextContent('From step assess · skill investigate v1 · write_up was skipped')
    expect(within(result).getByText('Encoded PowerShell from Word.')).toBeInTheDocument()
  })

  it('lists an agent step’s tool calls, each with its input and output', async () => {
    openRun()
    const user = userEvent.setup()
    const assess = await row('assess')

    await user.click(within(assess).getByText('Show tool calls (1)'))

    const calls = within(assess).getByRole('list', { name: 'Tool calls of assess' })
    expect(calls).toHaveTextContent('catalog_candidates')
    await user.click(within(calls).getByText('Input and output'))
    expect(within(calls).getByRole('list', { name: 'Techniques' })).toHaveTextContent('T1059.001')
    expect(within(calls).getByText('two rules watch this')).toBeInTheDocument()
  })

  it('lists a loop’s items by what they were, each opening to its steps', async () => {
    openRun({
      'GET /api/workflow-runs/70/steps/lookups/input': given('lookups', { type: 'for_each', input: { items: [
        '203.0.113.50', { index: 1, value: '10.0.0.1' }] } }),
      'GET /api/workflow-runs/70/steps/look/input?item_key=1': given('look', { item_key: '1', in_loop: true, item: '10.0.0.1', input: { value: '10.0.0.1' } }),
    })
    const user = userEvent.setup()
    const loop = await row('lookups')
    expect(loop).toHaveTextContent('2 items, 1 failed · claude-haiku-5-5 · 40 tokens')

    await user.click(within(loop).getByText('Show items (2)'))
    const items = within(loop).getByRole('list', { name: 'Items of lookups' })
    expect(await within(items).findByText(/203\.0\.113\.50/)).toBeInTheDocument()
    const [first, second] = [...items.children] as HTMLElement[]
    expect(first).toHaveTextContent('Item 1 · 203.0.113.50 · Done')
    expect(second).toHaveTextContent('Item 2 · 10.0.0.1 · Failed') // an object by its first text field

    await user.click(second.querySelector('summary')!)
    expect(within(second).getByText('not a public address')).toBeInTheDocument()
    await user.click(within(second).getByText('Show input'))
    expect(await within(second).findByText('Value')).toBeInTheDocument()
  })

  it.each([
    ['steps that are not a list', { steps: 'not a list' }],
    ['steps that are not step objects', { steps: [null, { type: 'tool' }] }],
])('still shows the steps and the result when the pinned version has %s', async (_, pinned) => {
    openRun({}, () => run, pinned)

    expect(await row('collect')).toHaveTextContent('Done')
    expect(await screen.findByRole('region', { name: 'Result' })).toHaveTextContent('From step assess')
  })

  it('keeps an input opened while the run went on, without fetching it again, when the run finishes', async () => {
    const running: WorkflowRun = { ...run, status: 'running', finished_at: null, current_step: 'assess', steps: run.steps.slice(0, 1) }
    let polls = 0
    const api = openRun({
      'GET /api/workflow-runs/70/steps/collect/input': given('collect', { input: { device: 'WS-014' } }),
      'GET /api/worker': () => ({ status: 200, body: { alive: true, last_seen_at: null, queued: 0, running: 1, orphaned: 0 } }),
    }, () => (polls++ === 0 ? running : run))
    const user = userEvent.setup()
    await user.click(within(await row('collect')).getByText('Show input'))
    expect(await screen.findByText('Device')).toBeInTheDocument()

    expect(await screen.findByRole('region', { name: 'Result' }, { timeout: 4000 })).toBeInTheDocument() // the next poll
    expect(screen.getByText('Device')).toBeInTheDocument()
    expect(api.calls.filter(({ route }) => route.endsWith('/steps/collect/input'))).toHaveLength(1)
  })
})
