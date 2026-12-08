import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import type { DataQueryExplanation, DataQueryVersion, Draft } from '../api'
import { fakeApi } from '../test/fakeApi'
import { AssistantPage } from './AssistantPage'

afterEach(() => {
  window.history.pushState(null, '', '/')
  vi.restoreAllMocks()
})

const counts = { pending_review: 0, approved: 0, rejected: 0 }
const document = {
  name: 'recent_rules', description: 'Rules drafted in the last `hours` hours.', dataset: 'detection_rules',
  input_schema: { type: 'object', required: ['hours'], properties: { hours: { type: 'integer' } } },
  where: [{ field: 'created_at', op: 'within_hours', value: '$input.hours' }], select: ['id', 'title'],
}
const explanation = (latest: number | null): DataQueryExplanation => ({
  dataset: { name: 'detection_rules', description: 'Detection rules, one row each.' },
  reads: [
    { field: 'created_at', type: 'datetime', description: 'When it was drafted.', untrusted: false, profile: false, returned: false },
    { field: 'id', type: 'string', description: "The rule's id.", untrusted: false, profile: false, returned: true },
    { field: 'title', type: 'string', description: "The rule's title.", untrusted: true, profile: false, returned: true },
  ],
  profile: null,
  filters: ['created_at is within the last N hours, where N is the input hours'],
  input_schema: document.input_schema,
  shape: 'One row per matching detection rule.',
  columns: [
    { name: 'id', type: 'string', nullable: false, source: 'the field' },
    { name: 'title', type: 'string', nullable: false, source: 'the field' },
  ],
  order: null, limit: null, rows: 'Returns at most 200 rows, the platform cap; the result says `truncated` when more match.',
  no_filters: null, row_cap: 200, timeout_seconds: 5, role: 'data_query_reader', latest_version: latest,
  used_by: { workflows: latest ? ['daily-rules'] : [], skills: [] },
})
const saved = (version: number, hidden = false): DataQueryVersion => ({
  name: 'recent_rules', hidden_by_built_in_tool: hidden, version, author: 'local', created_at: '2026-12-06T10:00:00Z', document,
})
const versions = [{ version: 2, author: 'local', created_at: '2026-12-06T10:00:00Z' }, { version: 1, author: 'local', created_at: '2026-12-05T10:00:00Z' }]

function open(path: string) {
  window.history.pushState(null, '', path)
  return render(<App />)
}

describe('Data queries in the library', () => {
  it('lists saved queries with their dataset and opens one', async () => {
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/workflows': () => ({ status: 200, body: [] }),
      'GET /api/skills': () => ({ status: 200, body: [] }),
      'GET /api/data-queries': () => ({ status: 200, body: [{ name: 'recent_rules', hidden_by_built_in_tool: false, description: document.description, dataset: 'detection_rules', latest_version: 2, author: 'local', updated_at: '2026-12-06T10:00:00Z' }] }),
      'GET /api/hunting-queries': () => ({ status: 200, body: [] }),
      'GET /api/data-queries/recent_rules': () => ({ status: 200, body: saved(2) }),
      'GET /api/data-queries/recent_rules/versions': () => ({ status: 200, body: versions }),
      'POST /api/data-queries/recent_rules/validate': () => ({ status: 200, body: { errors: [], explanation: explanation(2) } }),
    })
    const user = userEvent.setup()
    open('/library')

    const row = (await screen.findByRole('link', { name: 'recent_rules' })).closest('tr')!
    expect(screen.getByRole('heading', { name: 'Data queries (1)' })).toBeInTheDocument()
    expect(row).toHaveTextContent('detection_rules')
    expect(row).toHaveTextContent('v2')

    await user.click(screen.getByRole('link', { name: 'recent_rules' }))
    expect(window.location.pathname).toBe('/library/data-queries/recent_rules')
    const panel = await screen.findByRole('region', { name: 'What it reads and returns' })
    expect(await within(panel).findByText(/Returns 1 untrusted field: title/)).toBeInTheDocument()
    expect(within(panel).getByText('Article text. No dataset contains it.')).toBeInTheDocument()
    expect(within(panel).getByRole('link', { name: 'daily-rules' })).toHaveAttribute('href', '/library/workflows/daily-rules')
  })

  it('says when a built-in tool has taken a saved query’s name, and offers no Edit', async () => {
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/data-queries/recent_rules': () => ({ status: 200, body: saved(2, true) }),
      'GET /api/data-queries/recent_rules/versions': () => ({ status: 200, body: versions }),
    })
    open('/library/data-queries/recent_rules')

    expect(await screen.findByText(/get the built-in tool; this query never runs/)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Edit' })).not.toBeInTheDocument()
  })
})

describe('Data query editor', () => {
  it('explains a new query beside its JSON, follows edits without moving focus, and saves', async () => {
    let stored = false
    const api = fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'POST /api/data-queries/new_query/validate': () => ({ status: 200, body: { errors: [], explanation: explanation(null) } }),
      'POST /api/data-queries/recent_rules/validate': (body) =>
        (body as { select?: string[] }).select?.includes('sigma_yaml')
          ? { status: 422, body: { detail: { errors: ["select.2: no field 'sigma_yaml' in dataset 'detection_rules'"] } } }
          : { status: 200, body: { errors: [], explanation: explanation(null) } },
      'GET /api/data-queries/recent_rules': () =>
        stored ? { status: 200, body: saved(1) } : { status: 404, body: { detail: { errors: ["Data query 'recent_rules' not found."] } } },
      'PUT /api/data-queries/recent_rules': () => {
        stored = true
        return { status: 201, body: saved(1) }
      },
      'GET /api/data-queries/recent_rules/versions': () => ({ status: 200, body: versions.slice(1) }),
    })
    open('/library/new/data-query')

    const panel = await screen.findByRole('region', { name: 'What saving approves' })
    expect(await within(panel).findByText(/a tool at once, with no restart/)).toBeInTheDocument()

    const json = screen.getByLabelText('Data query (JSON)')
    json.focus()
    fireEvent.change(json, { target: { value: JSON.stringify({ ...document, select: ['id', 'title', 'sigma_yaml'] }, null, 2) } })
    expect(within(panel).getByText('Checking…')).toBeInTheDocument() // the old explanation is not shown for new text
    expect(await screen.findByRole('heading', { name: /1 problem\. Saving would be refused/ })).toBeInTheDocument()
    expect(screen.getByText("no field 'sigma_yaml' in dataset 'detection_rules'")).toBeInTheDocument()
    expect(json).toHaveFocus()

    fireEvent.change(json, { target: { value: '{"name": ' } })
    expect(screen.getByText(/Not valid JSON/)).toBeInTheDocument()
    expect(json).toHaveFocus()

    fireEvent.change(json, { target: { value: JSON.stringify(document, null, 2) } })
    expect(await within(panel).findByText(/Returns 1 untrusted field: title/)).toBeInTheDocument()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Save' }))

    expect(await screen.findByText('Saved as version 1. Callers get it from their next call.')).toBeInTheDocument()
    expect(window.location.pathname).toBe('/library/data-queries/recent_rules')
    expect(api.calls.find((call) => call.route === 'PUT /api/data-queries/recent_rules')?.body).toEqual(document)
  })

  it('keeps the edit when someone else saved at the same moment', async () => {
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/data-queries/recent_rules': () => ({ status: 200, body: saved(2) }),
      'GET /api/data-queries/recent_rules/versions': () => ({ status: 200, body: versions }),
      'POST /api/data-queries/recent_rules/validate': () => ({ status: 200, body: { errors: [], explanation: explanation(2) } }),
      'PUT /api/data-queries/recent_rules': () => ({ status: 409, body: { detail: { errors: ["'recent_rules' was saved by someone else at the same time. Save again."] } } }),
    })
    open('/library/data-queries/recent_rules/edit')

    const panel = await screen.findByRole('region', { name: 'What saving approves' })
    expect(await within(panel).findByText(/Saving makes version 3\. Runs don't pin/)).toBeInTheDocument()
    const json = screen.getByLabelText('Data query (JSON)')
    const edited = JSON.stringify({ ...document, description: 'Rules from the last hours.' }, null, 2)
    fireEvent.change(json, { target: { value: edited } })
    await userEvent.setup().click(screen.getByRole('button', { name: 'Save' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(/saved by someone else at the same time.*Your edit is still here/)
    expect(json).toHaveValue(edited)
  })

  it('refuses a new query whose name is taken before saving, and moves focus to why', async () => {
    const api = fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'POST /api/data-queries/new_query/validate': () => ({ status: 200, body: { errors: [], explanation: explanation(null) } }),
      'POST /api/data-queries/recent_rules/validate': () => ({ status: 200, body: { errors: [], explanation: explanation(2) } }),
      'GET /api/data-queries/recent_rules': () => ({ status: 200, body: saved(2) }),
    })
    open('/library/new/data-query')
    await screen.findByText(/a tool at once, with no restart/)

    fireEvent.change(screen.getByLabelText('Data query (JSON)'), { target: { value: JSON.stringify(document, null, 2) } })
    expect(await screen.findByText(/already exists \(version 2\)/)).toBeInTheDocument()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Save' }))

    const heading = await screen.findByRole('heading', { name: '1 problem. Nothing was saved.' })
    expect(heading).toHaveFocus()
    expect(screen.getByText("'recent_rules' already exists: open it to edit it, or choose another name.")).toBeInTheDocument()
    expect(api.calls.some((call) => call.route.startsWith('PUT '))).toBe(false)
  })

  it('says when someone else saved a version between opening and saving', async () => {
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/data-queries/recent_rules': () => ({ status: 200, body: saved(2) }),
      'GET /api/data-queries/recent_rules/versions': () => ({ status: 200, body: versions }),
      'POST /api/data-queries/recent_rules/validate': () => ({ status: 200, body: { errors: [], explanation: explanation(2) } }),
      'PUT /api/data-queries/recent_rules': () => ({ status: 201, body: saved(4) }),
    })
    open('/library/data-queries/recent_rules/edit')
    await screen.findByText(/Saving makes version 3\. Runs don't pin/)

    fireEvent.change(screen.getByLabelText('Data query (JSON)'), { target: { value: JSON.stringify({ ...document, limit: 5 }, null, 2) } })
    await userEvent.setup().click(screen.getByRole('button', { name: 'Save' }))

    expect(await screen.findByText(/Saved as version 4\..*Version 3 was saved by someone else after you opened version 2/)).toBeInTheDocument()
  })
})

describe('A data query draft', () => {
  const draft: Draft = {
    id: 21, kind: 'data_query', slug: 'recent_rules', name: 'recent_rules', note: 'Counts the rules drafted lately.',
    author: 'local', run_id: 42, created_at: '2026-12-06T10:00:00Z', document, base_version: null, latest_version: null,
  }

  it('is listed under the assistant reply and opens in the data query editor', async () => {
    fakeApi({
      'GET /api/worker': () => ({ status: 200, body: { alive: true, last_seen_at: null, queued: 0, running: 0, orphaned: 0 } }),
      'POST /api/assistant/messages': () => ({ status: 202, body: { id: 42, status: 'queued', steps: [] } }),
      'GET /api/workflow-runs/42': () => ({ status: 200, body: {
        id: 42, workflow: 'assistant', workflow_version: 1, status: 'succeeded', input: {}, queued_at: '2026-12-06T10:00:00Z',
        started_at: '2026-12-06T10:00:00Z', finished_at: '2026-12-06T10:00:09Z', current_step: 'reply', tokens_used: 9000,
        token_budget: 60000, error: null, rerun_of: null, skill_versions: {}, started_by: 'local', cancel_requested: false,
        steps: [{ step_id: 'reply', item_key: '', status: 'succeeded', output: { reply: 'Drafted recent_rules.', needs_answer: false },
          error: null, tokens_used: 9000, model: 'claude', reused_from: null, started_at: null, finished_at: null, trace: null }],
      } }),
      'GET /api/drafts?run_id=42': () => ({ status: 200, body: [draft] }),
    })
    const user = userEvent.setup()
    render(<AssistantPage onNavigate={() => {}} pollMs={5} />)

    await user.type(screen.getByLabelText('Message'), 'Rules drafted lately')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    const drafts = await screen.findByRole('region', { name: 'Drafts' })
    expect(within(drafts).getByText('Data query')).toBeInTheDocument()
    expect(within(drafts).getByRole('link', { name: 'Open in editor' })).toHaveAttribute('href', '/library/new/data-query?draft=21')
  })

  it('opens beside what saving approves, unsaved until saved', async () => {
    const api = fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/drafts/21': () => ({ status: 200, body: draft }),
      'POST /api/data-queries/recent_rules/validate': () => ({ status: 200, body: { errors: [], explanation: explanation(null) } }),
      'GET /api/data-queries/recent_rules': () => ({ status: 404, body: { detail: { errors: ['not found'] } } }),
      'PUT /api/data-queries/recent_rules': () => ({ status: 201, body: saved(1) }),
    })
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    const user = userEvent.setup()
    open('/library/new/data-query?draft=21')

    expect(await screen.findByText(/Draft #21 from the library assistant\. Not saved yet/)).toBeInTheDocument()
    expect(screen.getByLabelText('Data query (JSON)')).toHaveValue(JSON.stringify(document, null, 2))
    const panel = screen.getByRole('region', { name: 'What saving approves' })
    expect(await within(panel).findByText(/Returns 1 untrusted field: title/)).toBeInTheDocument()

    await user.click(screen.getByRole('link', { name: 'Library' }))
    expect(confirm).toHaveBeenCalledWith('Leave without saving draft #21?')
    expect(window.location.pathname).toBe('/library/new/data-query')

    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(api.calls.some((call) => call.route === 'PUT /api/data-queries/recent_rules')).toBe(true))
  })

  it('opens over the version saved since it was drafted', async () => {
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/drafts/21': () => ({ status: 200, body: { ...draft, latest_version: 2 } }),
      'GET /api/data-queries/recent_rules': () => ({ status: 200, body: saved(2) }),
      'GET /api/data-queries/recent_rules/versions': () => ({ status: 200, body: versions }),
      'POST /api/data-queries/recent_rules/validate': () => ({ status: 200, body: { errors: [], explanation: explanation(2) } }),
    })
    open('/library/new/data-query?draft=21')

    expect(await screen.findByText(/This data query was new when the draft was made/)).toBeInTheDocument()
    expect(window.location.pathname + window.location.search).toBe('/library/data-queries/recent_rules/edit?draft=21')
    expect(screen.getByLabelText('Data query (JSON)')).toHaveValue(JSON.stringify(document, null, 2))
  })

  it('can be saved over an identical version, which saves nothing', async () => {
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/drafts/21': () => ({ status: 200, body: { ...draft, base_version: 2, latest_version: 2 } }),
      'GET /api/data-queries/recent_rules': () => ({ status: 200, body: saved(2) }),
      'GET /api/data-queries/recent_rules/versions': () => ({ status: 200, body: versions }),
      'POST /api/data-queries/recent_rules/validate': () => ({ status: 200, body: { errors: [], explanation: explanation(2) } }),
      'PUT /api/data-queries/recent_rules': () => ({ status: 200, body: saved(2) }),
    })
    open('/library/data-queries/recent_rules/edit?draft=21')

    expect(await screen.findByText(/Draft #21 from the library assistant, made from version 2/)).toBeInTheDocument()
    const save = screen.getByRole('button', { name: 'Save' })
    expect(save).toBeEnabled()
    await userEvent.setup().click(save)
    expect(await screen.findByText('No changes: identical to version 2, so nothing was saved.')).toBeInTheDocument()
  })

  it('refuses a draft of another kind', async () => {
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/drafts/22': () => ({ status: 200, body: { ...draft, id: 22, kind: 'skill', slug: 'summarise' } }),
    })
    open('/library/new/data-query?draft=22')

    expect(await screen.findByRole('alert')).toHaveTextContent("draft #22 is the skill 'summarise', not this data query.")
  })
})
