import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import type { WorkflowRun, WorkflowRunSummary } from '../api'
import { fakeApi } from '../test/fakeApi'
import { RunsPage } from './RunsPage'
import { parseRunsQuery, runsHref } from './runs'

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
    expect(rows[2]).toHaveTextContent('Queued by the schedule (2026-12-09)')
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

  it('refreshes while a run is active and stops once none is', async () => {
    let calls = 0
    const api = fakeApi({
      'GET /api/workflows': () => ({ status: 200, body: workflows }),
      'GET /api/workflow-runs?limit=50': async () => {
        calls += 1
        const body = [calls < 3 ? summary({ status: 'running', current_step: 'extract', finished_at: null }) : summary({})]
        await new Promise((resolve) => setTimeout(resolve, 30)) // slower than the refresh: no answer may be thrown away
        return { status: 200, body }
      },
      'GET /api/worker': () => ({ status: 200, body: { alive: true, last_seen_at: null, queued: 0, running: 1, orphaned: 0 } }),
    })
    render(<RunsPage search="" onNavigate={vi.fn()} pollMs={5} />)

    expect(await screen.findByText('Running: extract')).toBeInTheDocument()
    expect(await screen.findByText('Finished')).toBeInTheDocument()
    await new Promise((resolve) => setTimeout(resolve, 80))
    expect(api.calls.filter((call) => call.route === 'GET /api/workflow-runs?limit=50')).toHaveLength(3)
  })

  it('never shows the previous filter’s runs under new filters, even when the new list fails', async () => {
    fakeApi({
      'GET /api/workflows': () => ({ status: 200, body: workflows }),
      'GET /api/workflow-runs?limit=50': () => ({ status: 200, body: [summary({})] }),
      'GET /api/workflow-runs?status=attention&limit=50': () => ({ status: 500, body: { detail: 'Internal Server Error' } }),
    })
    const { rerender } = render(<RunsPage search="" onNavigate={vi.fn()} />)
    expect(await screen.findByRole('link', { name: '#17' })).toBeInTheDocument()

    rerender(<RunsPage search="?status=attention" onNavigate={vi.fn()} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load runs')
    expect(screen.queryByRole('link', { name: '#17' })).not.toBeInTheDocument()
  })

  it('shows a filter for a workflow it does not offer, and an assistant run by its message', async () => {
    fakeApi({
      'GET /api/workflows': () => ({ status: 200, body: workflows }),
      'GET /api/workflow-runs?workflow=retired&limit=50': () => ({ status: 200, body: [
        summary({ workflow: 'retired', workflow_name: 'Retired workflow', input: { note: 'x'.repeat(500) }, article_title: null }),
      ] }),
      'GET /api/workflow-runs?workflow=assistant&limit=50': () => ({ status: 200, body: [
        summary({ workflow: 'assistant', workflow_name: 'Library assistant', article_title: null,
          input: { message: 'Run the briefing', conversation: [{ role: 'user', text: 'y'.repeat(5000) }] } }),
      ] }),
    })
    const { rerender } = render(<RunsPage search="?workflow=retired" onNavigate={vi.fn()} />)
    const row = (await screen.findAllByRole('row'))[1]
    await waitFor(() => expect(screen.getByLabelText('Workflow')).toHaveDisplayValue('Retired workflow'))
    expect(row).toHaveTextContent(`note ${'x'.repeat(80)}…`)
    expect(row.textContent?.length).toBeLessThan(300)

    rerender(<RunsPage search="?workflow=assistant" onNavigate={vi.fn()} />)
    const reply = await screen.findByText('“Run the briefing”')
    expect(reply.closest('tr')?.textContent).not.toContain('yyy') // the conversation isn't dumped
  })
})

describe('Runs filters in the address', () => {
  it('round-trips, and drops what it does not understand', () => {
    const query = { workflow: 'soc-briefing-iocs', status: 'finished' as const, decision: 'waiting' as const, article: 72 }
    expect(parseRunsQuery(runsHref(query).split('?')[1])).toEqual(query)
    expect(runsHref({ workflow: null, status: null, decision: null, article: null })).toBe('/workflow-runs')
    expect(parseRunsQuery('?status=bogus&decision=maybe&article=abc')).toEqual({ workflow: null, status: null, decision: null, article: null })
    expect(parseRunsQuery('?article=0').article).toBeNull()
    expect(parseRunsQuery('?article=1.5').article).toBeNull()
  })
})
