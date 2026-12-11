import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it } from 'vitest'

import { App } from '../App'
import type { ReviewRequest, WorkflowRun, WorkflowRunSummary, WorkflowStep } from '../api'
import { fakeApi } from '../test/fakeApi'

afterEach(() => window.history.pushState(null, '', '/'))

const step = (step_id: string, output: unknown, extra: Partial<WorkflowStep> = {}): WorkflowStep => ({
  step_id, item_key: '', status: 'succeeded', output, error: null, tokens_used: 0, model: null, reused_from: null,
  started_at: '2026-12-11T10:00:00Z', finished_at: '2026-12-11T10:00:02Z', trace: null, ...extra,
})
const RUN: WorkflowRun = {
  id: 70, workflow: 'endpoint-investigation', workflow_name: 'Endpoint investigation', workflow_version: 2, skill_versions: {},
  status: 'succeeded', input: { alert_title: 'Suspicious rundll32', device_name: 'WS-0142' }, started_by: 'local',
  queued_at: '2026-12-11T10:00:00Z', started_at: '2026-12-11T10:00:00Z', finished_at: '2026-12-11T10:00:09Z', current_step: null,
  tokens_used: 4210, token_budget: 100000, cancel_requested: false, error: null, rerun_of: null,
  decision: { status: 'waiting', count: 1, waiting: 1, decided_by: null, decided_at: null },
  steps: [
    step('collect', { rows: [] }),
    step('assess', { risk: 'elevated' }),
    step('write_up', null, { status: 'skipped' }),
    step('ask', { review_id: 5, status: 'waiting', created: true }),
  ],
}
const VERSION = {
  slug: 'endpoint-investigation', name: 'Endpoint investigation', version: 2, author: 'local', created_at: '2026-12-11T09:00:00Z',
  document: { steps: [
    { id: 'collect', type: 'tool', tool: 'device_processes' },
    { id: 'assess', type: 'skill', skill: 'assess-endpoint' },
    { id: 'write_up', type: 'skill', skill: 'write-up' },
    { id: 'ask', type: 'tool', tool: 'request_review' },
  ] },
}
const REQUEST: ReviewRequest = {
  id: 5, run_id: 70, step_id: 'ask', subject: '', title: 'Elevated risk on WS-0142', question: 'Isolate WS-0142 and open an incident?',
  evidence: { risk: 'elevated', findings: ['rundll32 loaded a DLL from C:\\Users\\Public'] }, status: 'waiting', note: null,
  decided_by: null, decided_at: null, created_at: '2026-12-11T10:00:09Z',
}
const DECIDED: ReviewRequest = { ...REQUEST, status: 'approved', note: 'Isolated.', decided_by: 'local', decided_at: '2026-12-11T10:05:00Z' }

function routes(extra: Parameters<typeof fakeApi>[0] = {}) {
  return fakeApi({
    'GET /api/rules/counts': () => ({ status: 200, body: { pending_review: 0, approved: 0, rejected: 0 } }),
    'GET /api/review-requests/counts': () => ({ status: 200, body: { waiting: 1 } }),
    'GET /api/workflow-runs/70': () => ({ status: 200, body: RUN }),
    'GET /api/workflows/endpoint-investigation/versions/2': () => ({ status: 200, body: VERSION }),
    'GET /api/review-requests?run_id=70': () => ({ status: 200, body: [REQUEST] }),
    ...extra,
  })
}

function open(path: string) {
  window.history.pushState(null, '', path)
  return render(<App />)
}

describe('A decision a run asked for', () => {
  it('takes the result’s place, and is decided once with a note', async () => {
    let waiting = 1
    const api = routes({
      'GET /api/review-requests/counts': () => ({ status: 200, body: { waiting } }),
      'GET /api/workflow-runs/70': () => ({ status: 200, body: waiting ? RUN : {
        ...RUN, decision: { status: 'approved', count: 1, waiting: 0, decided_by: 'local', decided_at: '2026-12-11T10:05:00Z' } } }),
      'POST /api/review-requests/5/decision': () => {
        waiting = 0
        return { status: 200, body: DECIDED }
      },
    })
    const user = userEvent.setup()
    open('/workflow-runs/70')

    const panel = await screen.findByRole('region', { name: 'Elevated risk on WS-0142' })
    expect(screen.getByText(/run #70 · Finished · decision waiting/)).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Result' })).not.toBeInTheDocument()
    expect(within(panel).getByText('Decision waiting')).toBeInTheDocument()
    expect(within(panel).getByText('Isolate WS-0142 and open an incident?')).toBeInTheDocument()
    const evidence = within(panel).getByRole('region', { name: 'Evidence' })
    expect(evidence).toHaveTextContent('rundll32 loaded a DLL from C:\\Users\\Public')
    expect(screen.getByRole('link', { name: 'Runs, 1 decision waiting' })).toBeInTheDocument()

    await user.type(within(panel).getByLabelText('Note (optional)'), 'Isolated.')
    await user.click(within(panel).getByRole('button', { name: 'Approve' }))

    expect(api.calls.find(({ route }) => route === 'POST /api/review-requests/5/decision')?.body).toEqual({ decision: 'approved', note: 'Isolated.' })
    const line = await within(panel).findByText(/^Approved by local · /)
    expect(line).toHaveFocus()
    expect(within(panel).getByText('Note: Isolated.')).toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
    expect(await screen.findByRole('link', { name: 'Runs' })).not.toHaveAttribute('title')
    expect(await screen.findByText(/run #70 · Finished · approved by local/)).toBeInTheDocument() // the run says so too
  })

  it('says when someone decided first, and keeps the note that was not saved', async () => {
    routes({
      'POST /api/review-requests/5/decision': () => ({ status: 409, body: { detail: { errors: ['Already decided'] } } }),
      'GET /api/review-requests/5': () => ({ status: 200, body: { ...DECIDED, status: 'rejected', note: null } }),
    })
    const user = userEvent.setup()
    open('/workflow-runs/70')

    const panel = await screen.findByRole('region', { name: 'Elevated risk on WS-0142' })
    await user.type(within(panel).getByLabelText('Note (optional)'), 'Looks bad')
    await user.click(within(panel).getByRole('button', { name: 'Approve' }))

    const alert = await within(panel).findByRole('alert')
    expect(alert).toHaveTextContent(/^Already decided: rejected by local at .+, before yours was sent\. Your decision wasn't saved\./)
    expect(alert).toHaveTextContent('Your note, not saved: Looks bad')
    expect(within(panel).getByText(/^Rejected by local · /)).toBeInTheDocument()
    expect(within(panel).getByText('No note.')).toBeInTheDocument()
  })

  it('shows one panel per request a loop filed, in the result’s place', async () => {
    const loop: WorkflowRun = {
      ...RUN, status: 'partially_succeeded', decision: { status: 'waiting', count: 2, waiting: 2, decided_by: null, decided_at: null },
      steps: [step('each', { succeeded: 2, failed: 1 }, { status: 'partially_succeeded' }),
        step('ask', { review_id: 5, status: 'waiting', created: true }, { item_key: '0' }),
        step('ask', null, { item_key: '1', status: 'failed', error: 'title: too short' }),
        step('ask', { review_id: 6, status: 'waiting', created: true }, { item_key: '2' })],
    }
    routes({
      'GET /api/workflow-runs/70': () => ({ status: 200, body: loop }),
      'GET /api/workflows/endpoint-investigation/versions/2': () => ({ status: 200, body: { ...VERSION, document: { steps: [
        { id: 'each', type: 'for_each', items: '$input.hosts', steps: [{ id: 'ask', type: 'tool', tool: 'request_review' }] }] } } }),
      'GET /api/review-requests?run_id=70': () => ({ status: 200, body: [
        { ...REQUEST, subject: 'WS-1', title: 'Isolate WS-1' }, { ...REQUEST, id: 6, subject: 'WS-3', title: 'Isolate WS-3' }] }),
    })
    open('/workflow-runs/70')

    expect(await screen.findByRole('region', { name: 'Isolate WS-1' })).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Isolate WS-3' })).toBeInTheDocument()
    expect(screen.getByText(/run #70 · Finished with errors · 2 decisions waiting/)).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Result' })).not.toBeInTheDocument()
  })

  it('shows the result as usual on a run that asked for nothing', async () => {
    const low: WorkflowRun = {
      ...RUN, decision: null,
      steps: [step('collect', { rows: [] }), step('assess', { risk: 'low' }), step('write_up', { summary: 'Benign admin tooling.' }),
        step('ask', null, { status: 'skipped' })],
    }
    routes({ 'GET /api/workflow-runs/70': () => ({ status: 200, body: low }) })
    open('/workflow-runs/70')

    const result = await screen.findByRole('region', { name: 'Result' })
    expect(result).toHaveTextContent('Benign admin tooling.')
    expect(screen.queryByText('Decision waiting')).not.toBeInTheDocument()
  })
})

describe('Decisions on the Runs list', () => {
  const summary = (over: Partial<WorkflowRunSummary>): WorkflowRunSummary => ({ ...RUN, ...over })

  it('says which runs wait for a decision, who decided the others, and filters by decision', async () => {
    const api = routes({
      'GET /api/workflows': () => ({ status: 200, body: [] }),
      'GET /api/workflow-runs?limit=50': () => ({ status: 200, body: [
        summary({}),
        summary({ id: 69, decision: { status: 'approved', count: 1, waiting: 0, decided_by: 'local', decided_at: '2026-12-11T09:00:00Z' } }),
        summary({ id: 68, decision: null }),
      ] }),
      'GET /api/workflow-runs?decision=waiting&limit=50': () => ({ status: 200, body: [summary({})] }),
    })
    const user = userEvent.setup()
    open('/workflow-runs')

    const rows = within(await screen.findByRole('table', { name: 'Workflow runs' })).getAllByRole('row').slice(1)
    expect(rows[0]).toHaveTextContent('FinishedDecision waiting')
    expect(rows[1]).toHaveTextContent('FinishedApproved by local')
    expect(rows[2]).not.toHaveTextContent(/decision|approved|rejected/i)
    expect(await screen.findByText('1 decision is waiting.')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Show those runs' }))

    expect(window.location.search).toBe('?decision=waiting')
    expect(screen.getByLabelText('Decision')).toHaveValue('waiting')
    expect(await screen.findByRole('link', { name: '#70' })).toBeInTheDocument()
    expect(api.calls.some(({ route }) => route === 'GET /api/workflow-runs?decision=waiting&limit=50')).toBe(true)
    expect(screen.queryByText('1 decision is waiting.')).not.toBeInTheDocument()
  })

  it('says so when no decision waits', async () => {
    routes({
      'GET /api/review-requests/counts': () => ({ status: 200, body: { waiting: 0 } }),
      'GET /api/workflows': () => ({ status: 200, body: [] }),
      'GET /api/workflow-runs?decision=waiting&limit=50': () => ({ status: 200, body: [] }),
    })
    open('/workflow-runs?decision=waiting')

    expect(await screen.findByText('No decisions are waiting.')).toBeInTheDocument()
  })
})
