import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import type { Draft, WorkflowRun } from '../api'
import { fakeApi } from '../test/fakeApi'
import { AssistantPage } from './AssistantPage'

afterEach(() => {
  window.history.pushState(null, '', '/')
  sessionStorage.clear()
  vi.restoreAllMocks()
})

const ALIVE = { alive: true, last_seen_at: null, queued: 0, running: 0, orphaned: 0 }
const DOCUMENT = {
  slug: 'title-list', name: 'Title list', description: 'Lists titles.', inputs: [], limits: { token_budget: 1000 },
  steps: [{ id: 'titles', type: 'tool', tool: 'list_titles', input: {} }],
}
const draft: Draft = {
  id: 12, kind: 'workflow', slug: 'title-list', name: 'Title list', note: 'Adds a description.', author: 'local',
  run_id: 42, created_at: '2026-12-04T10:00:00Z', document: DOCUMENT, base_version: 3, latest_version: 3,
}

function run(status: WorkflowRun['status'], output: unknown = null): WorkflowRun {
  return {
    id: 42, workflow: 'assistant', workflow_version: 1, status, input: {}, queued_at: '2026-12-04T10:00:00Z',
    started_at: status === 'queued' ? null : '2026-12-04T10:00:00Z',
    finished_at: status === 'succeeded' || status === 'failed' ? '2026-12-04T10:00:18Z' : null, current_step: 'reply',
    tokens_used: status === 'queued' ? 0 : 23410, token_budget: 60000, error: status === 'failed' ? 'the model stopped' : null,
    rerun_of: null, skill_versions: {}, started_by: 'local', cancel_requested: false,
    steps:
      status === 'queued'
        ? []
        : [{
            step_id: 'reply', item_key: '', status: status === 'succeeded' ? 'succeeded' : 'failed', output, error: null,
            tokens_used: 23410, model: 'claude', reused_from: null, started_at: '2026-12-04T10:00:00Z', finished_at: null,
            trace: { turns: 3, stop: 'answered', calls: [
              { turn: 1, tool: 'get_definition', input: { kind: 'workflow', slug: 'title-list' }, status: 'ok', output: {} },
              { turn: 2, tool: 'save_draft', input: { kind: 'workflow' }, status: 'error', error: 'Not saved' },
              { turn: 3, tool: 'save_draft', input: { kind: 'workflow' }, status: 'ok', output: {} },
            ] },
          }],
  }
}

describe('Library assistant', () => {
  it('sends a message, follows the run to its reply and lists the draft to open', async () => {
    let polls = 0
    const api = fakeApi({
      'GET /api/worker': () => ({ status: 200, body: ALIVE }),
      'POST /api/assistant/messages': () => ({ status: 202, body: run('queued') }),
      'GET /api/workflow-runs/42': () => ({
        status: 200,
        body: polls++ < 1 ? run('queued') : run('succeeded', { reply: 'Drafted title-list with a description.' }),
      }),
      'GET /api/drafts?run_id=42': () => ({ status: 200, body: [{ ...draft, id: 11 }, draft] }),
    })
    const navigate = vi.fn()
    const user = userEvent.setup()
    const { unmount } = render(<AssistantPage onNavigate={navigate} pollMs={5} />)

    await user.click(screen.getByRole('button', { name: 'Use this example' }))
    expect(api.calls.some((call) => call.route.startsWith('POST'))).toBe(false)
    await user.clear(screen.getByLabelText('Message'))
    await user.type(screen.getByLabelText('Message'), 'Add a description to title-list')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    expect(api.calls.find((call) => call.route.startsWith('POST'))?.body).toEqual({
      message: 'Add a description to title-list', conversation: [] })
    expect(await screen.findByText('Queued. Waiting for the worker…')).toBeInTheDocument()

    expect(await screen.findByText('Drafted title-list with a description.')).toBeInTheDocument()
    expect(screen.queryByText('Needs your answer')).not.toBeInTheDocument() // a reply from before needs_answer
    expect(screen.getByText(/23,410 of 60,000 tokens/)).toBeInTheDocument()
    expect(screen.getByText('3 tool calls, 1 not ok')).toBeInTheDocument()
    // The assistant saved title-list twice; the later draft is the one to open.
    const drafts = screen.getByRole('region', { name: 'Drafts' })
    expect(within(drafts).getByText('Drafts saved (1)')).toBeInTheDocument()
    expect(within(drafts).getByText('Edits')).toBeInTheDocument()
    expect(within(drafts).getByRole('link', { name: 'Open in editor' })).toHaveAttribute(
      'href', '/library/workflows/title-list/edit?draft=12')
    await user.click(within(drafts).getByRole('link', { name: 'Open in editor' }))
    expect(navigate).toHaveBeenCalledWith('/library/workflows/title-list/edit?draft=12')

    // Coming back to the page brings the conversation back, and the next message carries it.
    unmount()
    render(<AssistantPage onNavigate={navigate} pollMs={5} />)
    expect(screen.getByText('Drafted title-list with a description.')).toBeInTheDocument()
    await user.type(screen.getByLabelText('Message'), 'Thanks')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    expect(api.calls.filter((call) => call.route.startsWith('POST')).at(-1)?.body).toEqual({
      message: 'Thanks',
      conversation: [
        { role: 'user', text: 'Add a description to title-list' },
        { role: 'assistant', text: 'Drafted title-list with a description.' },
      ],
    })
  })

  it('keeps the message when the day’s messages are used up, and offers Send again after a failed run', async () => {
    let refuse = true
    const api = fakeApi({
      'GET /api/worker': () => ({ status: 200, body: { ...ALIVE, alive: false } }),
      'POST /api/assistant/messages': () =>
        refuse
          ? { status: 429, body: { detail: { errors: ["The assistant's 20 messages for today are used up; it takes messages again after midnight UTC."] } } }
          : { status: 202, body: run('queued') },
      'GET /api/workflow-runs/42': () => ({ status: 200, body: run('failed') }),
      'GET /api/drafts?run_id=42': () => ({ status: 200, body: [draft] }),
    })
    const user = userEvent.setup()
    render(<AssistantPage onNavigate={() => {}} pollMs={5} />)

    expect(await screen.findByText('No worker is running')).toBeInTheDocument()
    await user.type(screen.getByLabelText('Message'), 'Make a skill')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('20 messages for today are used up')
    expect(screen.getByLabelText('Message')).toHaveValue('Make a skill')

    refuse = false
    await user.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByText('No reply: the model stopped')).toBeInTheDocument()
    expect(screen.getByText('It saved 1 draft before it stopped')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Send again' }))
    const posts = api.calls.filter((call) => call.route.startsWith('POST'))
    expect(posts.at(-1)?.body).toEqual({ message: 'Make a skill', conversation: [] })
    // The failed exchange stays, with the draft it saved, beside the new one.
    await waitFor(() => expect(screen.getAllByText('No reply: the model stopped')).toHaveLength(2))
    expect(screen.getAllByRole('link', { name: 'Open in editor' }).length).toBeGreaterThanOrEqual(1)
  })

  it('marks a reply that asks a question, and sends the answer with the question', async () => {
    const question = 'Enrich from which source: the catalog or the article itself?'
    let sent = 0
    const api = fakeApi({
      'GET /api/worker': () => ({ status: 200, body: ALIVE }),
      'POST /api/assistant/messages': () => ({ status: 202, body: { ...run('queued'), id: sent++ === 0 ? 42 : 43 } }),
      'GET /api/workflow-runs/42': () => ({ status: 200, body: run('succeeded', { reply: question, needs_answer: true }) }),
      'GET /api/workflow-runs/43': () => ({
        status: 200, body: { ...run('succeeded', { reply: 'Drafted enrich-iocs.', needs_answer: false }), id: 43 } }),
      'GET /api/drafts?run_id=42': () => ({ status: 200, body: [] }),
      'GET /api/drafts?run_id=43': () => ({ status: 200, body: [] }),
    })
    const user = userEvent.setup()
    render(<AssistantPage onNavigate={() => {}} pollMs={5} />)

    await user.type(screen.getByLabelText('Message'), 'A workflow that enriches IOCs')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByText(question)).toBeInTheDocument()
    expect(screen.getByText('Needs your answer')).toBeInTheDocument()
    expect(screen.getByText(/No draft yet/)).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Drafts' })).not.toBeInTheDocument()
    await waitFor(() => expect(screen.getByLabelText('Message')).toHaveFocus())
    expect(screen.getByLabelText('Message')).toHaveAccessibleDescription(/Needs your answer/)

    await user.type(screen.getByLabelText('Message'), 'The catalog')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    expect(api.calls.filter((call) => call.route.startsWith('POST')).at(-1)?.body).toEqual({
      message: 'The catalog',
      conversation: [
        { role: 'user', text: 'A workflow that enriches IOCs' },
        { role: 'assistant', text: question },
      ],
    })
    // Once answered, the question no longer waits on anyone.
    expect(await screen.findByText('Drafted enrich-iocs.')).toBeInTheDocument()
    expect(screen.getByText(question)).toBeInTheDocument()
    expect(screen.queryByText('Needs your answer')).not.toBeInTheDocument()
  })

  it('sends the last 10 messages of exchanges that got a reply', async () => {
    const reply = (runId: number, text: string | null) => ({
      role: 'assistant', runId, done: true, status: text ? 'succeeded' : 'failed', reply: text,
      failure: text ? null : 'No reply: x', tokens: 1, budget: 2, took: null, trace: null, drafts: [],
    })
    const stored = [1, 2, 3, 4, 5, 6, 7].flatMap((n) => [
      { role: 'user', text: `ask ${n}` },
      reply(n, n === 4 ? null : `answer ${n}`),
    ])
    sessionStorage.setItem('library-assistant', JSON.stringify(stored))
    const api = fakeApi({
      'GET /api/worker': () => ({ status: 200, body: ALIVE }),
      'POST /api/assistant/messages': () => ({ status: 202, body: run('queued') }),
      'GET /api/workflow-runs/42': () => ({ status: 200, body: run('queued') }),
    })
    const user = userEvent.setup()
    render(<AssistantPage onNavigate={() => {}} pollMs={5} />)

    expect(screen.getByText(/The assistant sees your last 10 messages/)).toBeInTheDocument()
    await user.type(screen.getByLabelText('Message'), 'next')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    const sent = api.calls.find((call) => call.route.startsWith('POST'))?.body as { conversation: { text: string }[] }
    expect(sent.conversation.map((turn) => turn.text)).toEqual([
      'ask 2', 'answer 2', 'ask 3', 'answer 3', 'ask 5', 'answer 5', 'ask 6', 'answer 6', 'ask 7', 'answer 7'])
  })
})

describe('Editing an assistant draft', () => {
  it('opens the draft over the latest version, says what saving does and saves the draft', async () => {
    const latest = { slug: 'title-list', name: 'Title list', version: 4, author: 'local', created_at: '2026-12-04T10:00:00Z',
      document: { ...DOCUMENT, description: '' } }
    const api = fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: { pending_review: 0, approved: 0, rejected: 0 } }),
      'GET /api/drafts/12': () => ({ status: 200, body: { ...draft, latest_version: 4 } }),
      'GET /api/workflows/title-list': () => ({ status: 200, body: latest }),
      'GET /api/workflows/title-list/versions': () => ({ status: 200, body: [{ version: 4 }, { version: 3 }] }),
      'PUT /api/workflows/title-list': () => ({ status: 201, body: { ...latest, version: 5 } }),
    })
    const user = userEvent.setup()
    window.history.pushState(null, '', '/library/workflows/title-list/edit?draft=12&view=json')
    render(<App />)

    expect(await screen.findByText(/Draft #12 from the library assistant, made from version 3/)).toHaveTextContent(
      'Saving makes version 5')
    expect(screen.getByText('Version 4 was saved after this draft was made')).toBeInTheDocument()
    expect(screen.getByLabelText('Definition (JSON)')).toHaveValue(JSON.stringify(DOCUMENT, null, 2))
    // The draft is an unsaved edit: leaving asks first.
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    await user.click(screen.getByRole('link', { name: 'Library' }))
    expect(confirm).toHaveBeenCalledWith('Leave without saving draft #12?')
    expect(window.location.pathname).toBe('/library/workflows/title-list/edit')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(api.calls.find((call) => call.route.startsWith('PUT'))?.body).toEqual(DOCUMENT)
    expect(window.location.pathname).toBe('/library/workflows/title-list')
  })

  it('opens a draft of a new definition over the version saved since', async () => {
    const skillDraft = { ...draft, kind: 'skill', slug: 'new-skill', document: { slug: 'new-skill', instructions: 'Do it.' },
      base_version: null, latest_version: 1 }
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: { pending_review: 0, approved: 0, rejected: 0 } }),
      'GET /api/drafts/12': () => ({ status: 200, body: skillDraft }),
      'GET /api/skills/new-skill': () => ({ status: 200, body: { slug: 'new-skill', name: 'New skill', version: 1,
        author: 'local', created_at: '2026-12-04T10:00:00Z', document: { slug: 'new-skill', instructions: 'Old.' } } }),
      'GET /api/skills/new-skill/versions': () => ({ status: 200, body: [{ version: 1 }] }),
    })
    window.history.pushState(null, '', '/library/new/skill?draft=12')
    render(<App />)

    expect(await screen.findByText(/was new when the draft was made/)).toBeInTheDocument()
    expect(window.location.pathname + window.location.search).toBe('/library/skills/new-skill/edit?draft=12')
    expect(screen.getByLabelText('Instructions')).toHaveValue('Do it.')
  })

  it('says when a draft cannot be loaded', async () => {
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: { pending_review: 0, approved: 0, rejected: 0 } }),
      'GET /api/drafts/99': () => ({ status: 404, body: { detail: { errors: ['Draft 99 not found'] } } }),
    })
    window.history.pushState(null, '', '/library/new/workflow?draft=99')
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Draft #99 could not be loaded: Draft 99 not found')
    expect(screen.getByRole('button', { name: 'Back to the assistant' })).toBeInTheDocument()
  })
})
