import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it } from 'vitest'

import { App } from '../App'
import type { WorkflowRun, WorkflowRunSummary } from '../api'
import { fakeApi } from '../test/fakeApi'

afterEach(() => window.history.pushState(null, '', '/'))

const counts = { pending_review: 0, approved: 0, rejected: 0 }
const summary = (over: Partial<WorkflowRunSummary>): WorkflowRunSummary => ({
  id: 17, workflow: 'soc-briefing-iocs', workflow_name: 'SOC briefing with IOCs', workflow_version: 1, status: 'succeeded',
  input: { article_id: 72 }, article_title: 'Operation Paper Lantern', queued_at: '2026-12-09T13:54:40Z',
  started_at: '2026-12-09T13:54:41Z', finished_at: '2026-12-09T13:54:45Z', current_step: null, tokens_used: 3298,
  token_budget: 150000, error: null, rerun_of: null, trigger: null, ...over,
})
const workflows = [
  { kind: 'workflow', slug: 'soc-briefing-iocs', name: 'SOC briefing with IOCs', latest_version: 1 },
  { kind: 'workflow', slug: 'daily-article-stats', name: 'Daily article stats', latest_version: 1 },
  { kind: 'workflow', slug: 'assistant', name: 'Library assistant', latest_version: 2 },
]

function open(path: string) {
  window.history.pushState(null, '', path)
  return render(<App />)
}

describe('Workflow runs', () => {
  it('is a tab that lists runs by workflow name and article, with their status in words', async () => {
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/workflows': () => ({ status: 200, body: workflows }),
      'GET /api/workflow-runs?limit=50': () => ({ status: 200, body: [
        summary({ id: 21, status: 'running', current_step: 'briefing', finished_at: null }),
        summary({}),
        summary({ id: 9, workflow: 'daily-article-stats', workflow_name: 'Daily article stats', input: { hours: 24, profile: 'detection' },
          article_title: null, status: 'failed', trigger: { type: 'schedule', key: 'schedule:2026-12-09', fired_at: '2026-12-09T07:00:00Z' } }),
      ] }),
      'GET /api/worker': () => ({ status: 200, body: { alive: true, last_seen_at: null, queued: 0, running: 1, orphaned: 0 } }),
    })
    open('/workflow-runs')

    expect(screen.getByRole('link', { name: 'Runs' })).toHaveAttribute('aria-current', 'page')
    const table = await screen.findByRole('table', { name: 'Workflow runs' })
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows[0]).toHaveTextContent('#21SOC briefing with IOCsArticle #72 · Operation Paper LanternRunning: briefing')
    expect(rows[1]).toHaveTextContent('Finished')
    expect(within(rows[1]).getByRole('link', { name: '#17' })).toHaveAttribute('href', '/workflow-runs/17')
    expect(rows[2]).toHaveTextContent('Daily article stats')
    expect(rows[2]).toHaveTextContent('hours 24 · profile detection')
    expect(rows[2]).toHaveTextContent('Failed')
    expect(rows[2]).toHaveTextContent('Queued by the daily schedule (2026-12-09)')
    // The assistant's own runs aren't offered as one of "all workflows", only on their own.
    const options = within(screen.getByLabelText('Workflow')).getAllByRole('option').map((option) => option.textContent)
    expect(options).toEqual(['All workflows', 'SOC briefing with IOCs', 'Daily article stats', 'Library assistant (its messages)'])
  })

  it('keeps its filters in the address, says when nothing matches, and a run goes back to the filtered list', async () => {
    const run: WorkflowRun = { ...summary({}), skill_versions: {}, started_by: 'local', cancel_requested: false, steps: [] }
    const api = fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/workflows': () => ({ status: 200, body: workflows }),
      'GET /api/workflow-runs?limit=50': () => ({ status: 200, body: [summary({})] }),
      'GET /api/workflow-runs?workflow=soc-briefing-iocs&limit=50': () => ({ status: 200, body: [summary({})] }),
      'GET /api/workflow-runs?workflow=soc-briefing-iocs&status=attention&limit=50': () => ({ status: 200, body: [] }),
      'GET /api/workflow-runs/17': () => ({ status: 200, body: run }),
      'GET /api/workflow-runs?workflow=soc-briefing-iocs&article_id=72': () => ({ status: 200, body: [run] }),
      'GET /api/workflows/soc-briefing-iocs/versions/1': () => ({ status: 404, body: { detail: 'gone' } }),
    })
    const user = userEvent.setup()
    open('/workflow-runs')
    await screen.findByRole('table', { name: 'Workflow runs' })

    await user.selectOptions(screen.getByLabelText('Workflow'), 'soc-briefing-iocs')
    expect(window.location.search).toBe('?workflow=soc-briefing-iocs')
    await user.selectOptions(screen.getByLabelText('Status'), 'attention')
    expect(window.location.search).toBe('?workflow=soc-briefing-iocs&status=attention')
    expect(await screen.findByText('No runs match these filters.')).toBeInTheDocument()
    expect(api.calls.some((call) => call.route === 'GET /api/workflow-runs?workflow=soc-briefing-iocs&status=attention&limit=50')).toBe(true)

    await user.selectOptions(screen.getByLabelText('Status'), '')
    await user.click(await screen.findByRole('link', { name: '#17' }))
    expect(await screen.findByRole('link', { name: '← Workflow runs' })).toHaveAttribute('href', '/workflow-runs?workflow=soc-briefing-iocs')
  })

  it('says when queued runs have no worker to take them', async () => {
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/workflows': () => ({ status: 200, body: workflows }),
      'GET /api/workflow-runs?limit=50': () => ({ status: 200, body: [summary({ status: 'queued', started_at: null, finished_at: null })] }),
      'GET /api/worker': () => ({ status: 200, body: { alive: false, last_seen_at: null, queued: 1, running: 0, orphaned: 0 } }),
    })
    open('/workflow-runs')

    expect(await screen.findByText(/1 run is waiting: no worker is running/)).toBeInTheDocument()
    expect(screen.getByText('Queued, no worker running')).toBeInTheDocument()
  })
})
