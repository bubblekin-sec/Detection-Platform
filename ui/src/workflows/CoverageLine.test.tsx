import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { WorkflowRun } from '../api'
import { fakeApi } from '../test/fakeApi'
import { CoverageLine } from './CoverageLine'

const LIST = 'GET /api/workflow-runs?workflow=article-coverage&article_id=10'

const queued: WorkflowRun = {
  id: 5,
  workflow: 'article-coverage',
  workflow_version: 1,
  skill_versions: {},
  status: 'queued',
  input: { article_id: 10 },
  started_by: 'local',
  queued_at: '2026-12-02T10:00:00Z',
  started_at: null,
  finished_at: null,
  current_step: null,
  tokens_used: 0,
  token_budget: 400000,
  cancel_requested: false,
  error: null,
  rerun_of: null,
  steps: [],
}

describe('CoverageLine', () => {
  it('starts a coverage check for the article and offers to open the run', async () => {
    const api = fakeApi({
      [LIST]: () => ({ status: 200, body: [] }),
      'POST /api/workflows/article-coverage/runs': () => ({ status: 202, body: queued }),
      'GET /api/workflow-runs/5': () => ({ status: 200, body: queued }),
      'GET /api/worker': () => ({ status: 200, body: { alive: true, last_seen_at: null, queued: 1, running: 0, orphaned: 0 } }),
    })
    const onOpenRun = vi.fn()
    const user = userEvent.setup()
    render(<CoverageLine articleId={10} onOpenRun={onOpenRun} pollMs={5} />)

    expect(await screen.findByText('Not checked yet.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Check coverage' }))

    expect(await screen.findByText('Run #5 queued.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Check/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: 'Open run' }))
    expect(onOpenRun).toHaveBeenCalledWith(5)
    expect(api.calls.find((call) => call.route === 'POST /api/workflows/article-coverage/runs')?.body).toEqual({
      input: { article_id: 10 },
    })
  })

  it('summarises the latest finished report', async () => {
    const finished: WorkflowRun = {
      ...queued,
      status: 'succeeded',
      finished_at: '2026-12-02T10:01:00Z',
      steps: [
        {
          step_id: 'report',
          item_key: '',
          status: 'succeeded',
          output: { behaviours: [], techniques: [], counts: { covered: 4, partially_covered: 3, not_covered: 6, not_assessed: 0 } },
          error: null,
          tokens_used: 0,
          model: null,
          reused_from: null,
          started_at: '2026-12-02T10:01:00Z',
          finished_at: '2026-12-02T10:01:00Z',
          trace: null,
        },
      ],
    }
    fakeApi({
      [LIST]: () => ({ status: 200, body: [finished] }),
      'GET /api/workflow-runs/5': () => ({ status: 200, body: finished }),
    })
    render(<CoverageLine articleId={10} onOpenRun={() => {}} />)

    expect(await screen.findByText('6 not covered · 3 partly covered · 4 covered · run #5, 2 Dec 2026')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open report' })).toHaveAttribute('href', '/workflow-runs/5')
    expect(screen.getByRole('button', { name: 'Check again' })).toBeEnabled()
  })

  it('says why a check could not start', async () => {
    fakeApi({
      [LIST]: () => ({ status: 200, body: [] }),
      'POST /api/workflows/article-coverage/runs': () => ({ status: 404, body: { detail: { errors: ["Workflow 'article-coverage' not found."] } } }),
    })
    const user = userEvent.setup()
    render(<CoverageLine articleId={10} onOpenRun={() => {}} />)

    await user.click(await screen.findByRole('button', { name: 'Check coverage' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Could not start the run: Workflow 'article-coverage' not found.")
  })
})
