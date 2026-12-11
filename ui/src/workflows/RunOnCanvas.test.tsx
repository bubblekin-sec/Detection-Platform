import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import type { ToolInfo, WorkflowRun, WorkflowStep } from '../api'
import { fakeApi } from '../test/fakeApi'
import type { WorkflowDoc } from './definitions'

afterEach(() => {
  window.history.pushState(null, '', '/')
  vi.restoreAllMocks()
})

const PROBE: WorkflowDoc = {
  slug: 'probe', name: 'Probe', description: 'Reads an article and looks up a technique.', trigger: { type: 'manual' },
  inputs: [{ name: 'article_id', type: 'integer', required: true }],
  limits: { token_budget: 1000 },
  steps: [
    { id: 'collect', type: 'tool', tool: 'get_article', input: { article_id: '$input.article_id' } },
    { id: 'lookup', type: 'tool', tool: 'lookup_technique', input: { technique: 'T1059' } },
    { id: 'write_up', type: 'tool', tool: 'lookup_technique', input: { technique: 'T1105' }, when: { value: '$steps.collect.output.title', in: ['Quiet'] } },
  ],
}
const tool = (name: string, input: ToolInfo['input_schema']): ToolInfo => ({
  name, description: `The ${name} tool.`, for_agents: false, input_schema: input, output_schema: { type: 'object', properties: { title: { type: 'string' } } },
  data_query_version: null,
})
const version = (number: number, document: WorkflowDoc = PROBE) => ({
  slug: 'probe', name: 'Probe', version: number, author: 'local', created_at: '2026-12-11T09:00:00Z', document,
})
const step = (step_id: string, extra: Partial<WorkflowStep> = {}): WorkflowStep => ({
  step_id, item_key: '', status: 'succeeded', output: { title: 'Loud' }, error: null, tokens_used: 0, model: null, reused_from: null,
  started_at: '2026-12-11T10:00:00Z', finished_at: '2026-12-11T10:00:01Z', trace: null, ...extra,
})
const run = (extra: Partial<WorkflowRun>): WorkflowRun => ({
  id: 90, workflow: 'probe', workflow_name: 'Probe', workflow_version: 4, skill_versions: {}, status: 'queued', input: { article_id: 12 },
  started_by: 'local', queued_at: '2026-12-11T10:00:00Z', started_at: null, finished_at: null, current_step: null, tokens_used: 0,
  token_budget: 1000, cancel_requested: false, error: null, rerun_of: null, steps: [], ...extra,
})
const FAILED = run({
  status: 'failed', started_at: '2026-12-11T10:00:00Z', finished_at: '2026-12-11T10:00:02Z',
  error: "Step 'lookup' failed: Hunting is not configured", steps: [step('collect'), step('lookup', { status: 'failed', output: null, error: 'Hunting is not configured' })],
})
const DONE = run({
  status: 'succeeded', started_at: '2026-12-11T10:00:00Z', finished_at: '2026-12-11T10:00:03Z',
  steps: [step('collect'), step('lookup', { output: { title: 'Command and Scripting Interpreter' } }), step('write_up', { status: 'skipped', output: null })],
})

function routes(extra: Parameters<typeof fakeApi>[0] = {}, latest: WorkflowDoc = PROBE, alive = true) {
  return fakeApi({
    'GET /api/rules/counts': () => ({ status: 200, body: { pending_review: 0, approved: 0, rejected: 0 } }),
    'GET /api/workflows/probe': () => ({ status: 200, body: version(4, latest) }),
    'GET /api/workflows/probe/versions': () => ({ status: 200, body: [{ version: 4 }] }),
    'GET /api/workflows/probe/versions/4': () => ({ status: 200, body: version(4, latest) }),
    'GET /api/tools': () => ({ status: 200, body: [tool('get_article', { properties: { article_id: { type: 'integer' } } }), tool('lookup_technique', { properties: { technique: { type: 'string' } } })] }),
    'GET /api/skills': () => ({ status: 200, body: [] }),
    'GET /api/worker': () => ({ status: 200, body: { alive, last_seen_at: null, queued: 0, running: 0, orphaned: 0 } }),
    ...extra,
  })
}

async function openEditor(path = '/library/workflows/probe/edit') {
  window.history.pushState(null, '', path)
  render(<App />)
  return screen.findByLabelText(/Graph of Probe/)
}

/** A node's run status: the word the canvas puts on it. */
const markOf = (graph: HTMLElement, id: string) =>
  within(graph).getByText(id, { selector: '.step-node-id' }).closest('.step-node')!.querySelector('.step-node-mark')?.textContent

async function selectStep(user: ReturnType<typeof userEvent.setup>, graph: HTMLElement, id: string) {
  within(graph).getByText(id, { selector: '.step-node-id' }).closest<HTMLElement>('.react-flow__node')!.focus()
  await user.keyboard('{Enter}')
}

describe('Running from the canvas', () => {
  it('checks the run input before saving anything', async () => {
    const api = routes()
    const user = userEvent.setup()
    await openEditor()

    await user.click(screen.getByRole('button', { name: 'Run v4' }))

    const runs = screen.getByRole('region', { name: 'Runs' })
    expect(within(runs).getByText('Required.')).toBeInTheDocument()
    expect(within(runs).getByLabelText('article_id')).toHaveFocus()
    expect(api.calls.some(({ route }) => route.startsWith('POST') || route.startsWith('PUT'))).toBe(false)
  })

  it('runs the saved version, follows it on the canvas and shows the selected step’s part in it', async () => {
    let polls = 0
    const api = routes({
      'POST /api/workflows/probe/runs': () => ({ status: 202, body: run({}) }),
      'GET /api/workflow-runs/90': () => ({ status: 200, body: polls++ === 0 ? run({}) : FAILED }),
      'GET /api/workflow-runs/90/steps/collect/input': () => ({ status: 200, body: {
        step_id: 'collect', item_key: '', type: 'tool', input: { article_id: 12 }, in_loop: false, item: null, when: null, error: null } }),
    })
    const user = userEvent.setup()
    const graph = await openEditor()

    await user.click(screen.getByRole('button', { name: 'Runs' }))
    await user.type(screen.getByLabelText('article_id'), '12')
    await user.click(within(screen.getByRole('form', { name: 'Run input' })).getByRole('button', { name: 'Run v4' }))

    expect(api.calls.find(({ route }) => route === 'POST /api/workflows/probe/runs')?.body).toEqual({ input: { article_id: 12 }, version: 4 })
    expect(api.calls.some(({ route }) => route.startsWith('PUT'))).toBe(false) // nothing to save
    expect(new URLSearchParams(window.location.search).get('run')).toBe('90')
    expect(await screen.findByRole('heading', { name: 'Runs' })).toHaveFocus()

    expect(await screen.findByText(/^Run #90 · v4 · Failed · at lookup: Step 'lookup' failed/, {}, { timeout: 4000 })).toBeInTheDocument()
    expect(markOf(graph, 'collect')).toBe('Done')
    expect(markOf(graph, 'lookup')).toBe('Failed')
    expect(markOf(graph, 'write_up')).toBe('Not run')
    expect(screen.getAllByRole('button', { name: 'Run v4' })[0]).toBeEnabled() // the header's, once the run has ended

    await selectStep(user, graph, 'collect')
    const runs = screen.getByRole('region', { name: 'Runs' })
    expect(within(runs).getByRole('heading', { name: 'Step collect' })).toBeInTheDocument()
    expect(await within(runs).findByText('Article ID')).toBeInTheDocument() // the input, open at once
    await selectStep(user, graph, 'write_up')
    expect(within(runs).getByText('Not run: the run stopped at lookup.')).toBeInTheDocument()
  })

  it('marks a finished run stale once the canvas changes, and saves as the next version to run again', async () => {
    const api = routes({
      'GET /api/workflow-runs/90': () => ({ status: 200, body: DONE }),
      'GET /api/workflow-runs/90/steps/write_up/input': () => ({ status: 200, body: {
        step_id: 'write_up', item_key: '', type: 'tool', input: null, in_loop: false, item: null,
        when: { reference: '$steps.collect.output.title', compared: 'Loud', held: false }, error: null } }),
      'PUT /api/workflows/probe': (body) => ({ status: 201, body: version(5, body as WorkflowDoc) }),
      'POST /api/workflows/probe/runs': () => ({ status: 202, body: run({ id: 91, workflow_version: 5 }) }),
      'GET /api/workflow-runs/91': () => ({ status: 200, body: run({ id: 91, workflow_version: 5 }) }),
      'GET /api/workflows/probe/versions/5': () => ({ status: 200, body: version(5) }),
    })
    const user = userEvent.setup()
    const graph = await openEditor('/library/workflows/probe/edit?run=90')

    expect(await within(graph).findByText('Skipped')).toBeInTheDocument()
    await selectStep(user, graph, 'write_up')
    await user.click(screen.getByRole('button', { name: /^Runs/ }))
    expect(await screen.findByText('Skipped: collect.output.title was Loud; it runs only when it is Quiet.')).toBeInTheDocument()
    expect(screen.getByLabelText('article_id')).toHaveValue('12') // the followed run's input

    await user.click(screen.getByRole('button', { name: 'Details' }))
    await user.click(screen.getByRole('button', { name: 'Delete' }))
    expect(markOf(graph, 'collect')).toBe('Done · v4')
    expect(screen.getAllByRole('button', { name: 'Save as v5 and run' })).toHaveLength(1) // the header's; Runs is hidden
    await user.click(screen.getByRole('button', { name: /^Runs/ }))
    expect(screen.getByText(/These results are from version 4\. The canvas has changed since; Run saves it as version 5/)).toBeInTheDocument()

    await user.click(screen.getAllByRole('button', { name: 'Save as v5 and run' })[0])
    expect(api.calls.find(({ route }) => route === 'POST /api/workflows/probe/runs')?.body).toEqual({ input: { article_id: 12 }, version: 5 })
    expect(await screen.findByText('Saved as version 5.')).toBeInTheDocument()
    expect(new URLSearchParams(window.location.search).get('run')).toBe('91')
    expect(window.location.pathname).toBe('/library/workflows/probe/edit')
  })

  it('asks before a save that switches a trigger on, and sends nothing until told to', async () => {
    const api = routes({
      'PUT /api/workflows/probe': (body) => ({ status: 201, body: version(5, body as WorkflowDoc) }),
    })
    const user = userEvent.setup()
    await openEditor('/library/workflows/probe/edit?view=json')
    const text = screen.getByRole('textbox', { name: /JSON/ })
    const scheduled = JSON.stringify({ ...PROBE, trigger: { type: 'schedule', daily_at: '07:00' } }, null, 2)
    await user.clear(text)
    await user.click(text)
    await user.paste(scheduled)

    const save = screen.getByRole('button', { name: 'Save' })
    await user.click(save)
    const question = screen.getByRole('alertdialog')
    expect(question).toHaveTextContent('Saving switches it on. Runs every day at 07:00 UTC.')
    expect(within(question).getByRole('button', { name: 'Save as v5' })).toHaveFocus()
    await user.click(within(question).getByRole('button', { name: 'Not now' }))
    expect(save).toHaveFocus()
    expect(api.calls.some(({ route }) => route.startsWith('PUT'))).toBe(false)

    await user.click(save)
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Save as v5' }))
    expect(await screen.findByText('Saved as version 5.')).toBeInTheDocument()
    // The saved version is the new base: another edit saves without asking again.
    await user.click(text)
    await user.keyboard('{End} ')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(api.calls.filter(({ route }) => route.startsWith('PUT'))).toHaveLength(2)
  })

  it('runs from the JSON view on the canvas, where the run input is', async () => {
    const api = routes()
    const user = userEvent.setup()
    window.history.pushState(null, '', '/library/workflows/probe/edit?view=json')
    render(<App />)
    await screen.findByRole('textbox', { name: /JSON/ })

    await user.click(screen.getByRole('button', { name: 'Run v4' }))

    const runs = await screen.findByRole('region', { name: 'Runs' })
    expect(within(runs).getByText('Required.')).toBeInTheDocument()
    expect(within(runs).getByLabelText('article_id')).toHaveFocus()
    expect(new URLSearchParams(window.location.search).get('view')).toBeNull()
    expect(api.calls.some(({ route }) => route.startsWith('POST') || route.startsWith('PUT'))).toBe(false)
  })

  it('keeps the marks when the run’s version can’t be read', async () => {
    routes({
      'GET /api/workflow-runs/90': () => ({ status: 200, body: FAILED }),
      'GET /api/workflows/probe/versions/4': () => ({ status: 500, body: { detail: 'boom' } }),
    })
    const graph = await openEditor('/library/workflows/probe/edit?run=90')

    expect(await within(graph).findByText('Failed')).toBeInTheDocument()
    expect(markOf(graph, 'collect')).toBe('Done')
  })

  it('fills the run input from the followed run even when the definition loads after it', async () => {
    let release = () => {}
    const loaded = new Promise<void>((resolve) => (release = resolve))
    routes({
      'GET /api/workflow-runs/90': () => ({ status: 200, body: DONE }),
      'GET /api/workflows/probe': async () => {
        await loaded
        return { status: 200, body: version(4) }
      },
    })
    const user = userEvent.setup()
    window.history.pushState(null, '', '/library/workflows/probe/edit?run=90')
    render(<App />)
    await new Promise((resolve) => setTimeout(resolve, 50)) // the run has answered
    release()
    await screen.findByLabelText(/Graph of Probe/)

    await user.click(screen.getByRole('button', { name: /^Runs/ }))
    expect(screen.getByLabelText('article_id')).toHaveValue('12')
  })

  it('keeps an edit made while a first save was being sent, unsaved, over the version it made', async () => {
    let release = () => {}
    const answered = new Promise<void>((resolve) => (release = resolve))
    const NEW: WorkflowDoc = { ...PROBE, slug: 'fresh', name: 'Fresh' }
    let gets = 0
    routes({
      // The new slug is free when checked, then saved.
      'GET /api/workflows/fresh': () => (gets++ === 0 ? { status: 404, body: { detail: 'not found' } } : { status: 200, body: { ...version(1, NEW), slug: 'fresh' } }),
      'GET /api/workflows/fresh/versions': () => ({ status: 200, body: [{ version: 1 }] }),
      'PUT /api/workflows/fresh': async (body) => {
        await answered
        return { status: 201, body: { ...version(1, body as WorkflowDoc), slug: 'fresh' } }
      },
      'GET /api/assistant/usage': () => ({ status: 200, body: { limit: 60, left: 60 } }),
      'GET /api/drafts?run_id=': () => ({ status: 200, body: [] }),
    })
    const user = userEvent.setup()
    window.history.pushState(null, '', '/library/new/workflow?view=json')
    render(<App />)
    const text = await screen.findByRole('textbox', { name: /JSON/ })
    await user.clear(text)
    await user.click(text)
    await user.paste(JSON.stringify(NEW, null, 2))

    await user.click(screen.getByRole('button', { name: 'Save' }))
    await user.click(text)
    await user.keyboard('{End}{Enter}')
    release()

    expect(await screen.findByText(/Saved as version 1\. What you changed while it saved is kept below, not saved yet\./)).toBeInTheDocument()
    expect(window.location.pathname).toBe('/library/workflows/fresh/edit')
    expect(screen.getByRole('textbox', { name: /JSON/ })).toHaveValue(`${JSON.stringify(NEW, null, 2)}
`)
    expect(screen.queryByText('No changes yet.')).not.toBeInTheDocument()
  })

  it('says when no worker is running before a run is started', async () => {
    routes({}, PROBE, false)
    const user = userEvent.setup()
    await openEditor()

    await user.click(screen.getByRole('button', { name: 'Runs' }))

    expect(await screen.findByText('No worker is running')).toBeInTheDocument()
  })

  it('opens a new workflow blank, on the assistant', async () => {
    routes({
      'GET /api/assistant/usage': () => ({ status: 200, body: { limit: 60, left: 60 } }),
      'GET /api/drafts?run_id=': () => ({ status: 200, body: [] }),
    })
    window.history.pushState(null, '', '/library/new/workflow')
    render(<App />)

    expect(await screen.findByRole('button', { name: 'Assistant' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: 'Save as v1 and run' })).toBeInTheDocument()
    expect([...document.querySelectorAll('.step-node')].map((node) => node.textContent)).toEqual(['TriggerManualSomeone starts itNo run input'])
  })
})
