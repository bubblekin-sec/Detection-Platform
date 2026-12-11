import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import type { Draft, WorkflowRun } from '../api'
import { fakeApi } from '../test/fakeApi'
import { AssistantPage } from './AssistantPage'

// A page still mounted when afterEach runs can write its transcript back to session storage (a drafts refresh
// resolving late), so each test also starts from an empty one.
beforeEach(() => sessionStorage.clear())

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

  it('lists each proposed run with its exact input and starts it only on Run, with the proposed version', async () => {
    const proposal = (id: number, articleId: number): Draft => ({
      ...draft, id, kind: 'run_request', slug: 'soc-briefing', name: 'SOC briefing for one article', note: `Briefs article ${articleId}.`,
      document: { kind: 'run_request', workflow: 'soc-briefing', version: 1, input: { article_id: articleId } },
      base_version: 1, latest_version: 2,
    })
    const api = fakeApi({
      'GET /api/worker': () => ({ status: 200, body: ALIVE }),
      'POST /api/assistant/messages': () => ({ status: 202, body: run('queued') }),
      'GET /api/workflow-runs/42': () => ({ status: 200, body: run('succeeded', { reply: 'Proposed two briefings.' }) }),
      'GET /api/drafts?run_id=42': () => ({ status: 200, body: [proposal(20, 23), proposal(21, 24), proposal(22, 25)] }),
      'POST /api/workflows/soc-briefing/runs': () => ({ status: 202, body: { ...run('queued'), id: 77 } }),
      'GET /api/workflow-runs/77': () => ({ status: 200, body: { ...run('succeeded', { summary: 'Done.' }), id: 77, workflow: 'soc-briefing' } }),
      'GET /api/articles/23': () => ({ status: 200, body: { id: 23, title: 'Operation Paper Lantern' } }),
      'GET /api/articles/24': () => ({ status: 404, body: { detail: 'Article 24 not found' } }),
      'GET /api/articles/25': () => ({ status: 500, body: { detail: 'Internal Server Error' } }),
    })
    const navigate = vi.fn()
    const user = userEvent.setup()
    const { unmount } = render(<AssistantPage onNavigate={navigate} pollMs={5} />)
    await user.type(screen.getByLabelText('Message'), 'Brief articles 23 and 24')
    await user.click(screen.getByRole('button', { name: 'Send' }))

    const proposed = await screen.findByRole('region', { name: 'Proposed runs' })
    expect(within(proposed).getByText(/Proposed runs \(3\): nothing runs until you start it/)).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Drafts' })).not.toBeInTheDocument()
    const rows = within(proposed).getAllByRole('listitem')
    expect(rows).toHaveLength(3) // one workflow on three articles: three proposals
    expect(rows[0]).toHaveTextContent('Proposed run · Not started')
    expect(await within(rows[0]).findByText('On article #23 · Operation Paper Lantern')).toBeInTheDocument()
    expect(await within(rows[1]).findByText('On article #24 · no such article: check the number before starting')).toBeInTheDocument()
    // Only a 404 says the number is wrong; any other failure says only that the title is missing.
    expect(await within(rows[2]).findByText("On article #25 · its title couldn't be loaded")).toBeInTheDocument()
    expect(rows[0]).toHaveTextContent('v2 saved since; this runs v1, as proposed')
    expect(rows[0]).toHaveTextContent('Nothing runs until you start it.')
    expect(api.calls.some((call) => call.route === 'POST /api/workflows/soc-briefing/runs')).toBe(false)

    await user.click(within(rows[0]).getByRole('button', { name: 'Start run of SOC briefing for one article' }))
    expect(api.calls.find((call) => call.route === 'POST /api/workflows/soc-briefing/runs')?.body).toEqual({
      input: { article_id: 23 }, version: 1 })
    // The card follows the run it started, and links to its result once it has finished.
    expect(await within(rows[0]).findByText('Run #77 · Finished')).toBeInTheDocument()
    expect(within(rows[0]).getByRole('link', { name: 'Open result →' })).toHaveAttribute('href', '/workflow-runs/77')
    expect(within(rows[1]).getByRole('button', { name: 'Start run of SOC briefing for one article' })).toBeInTheDocument()

    // Coming back to the page keeps it started, so a second click can't start it twice.
    unmount()
    render(<AssistantPage onNavigate={navigate} pollMs={5} />)
    expect(await screen.findByRole('link', { name: 'Open result →' })).toBeInTheDocument()
  })

  it('marks proposals from a reply that stopped part way, and a start whose answer never came back', async () => {
    const proposal: Draft = {
      ...draft, id: 20, kind: 'run_request', slug: 'soc-briefing', name: 'SOC briefing',
      document: { kind: 'run_request', workflow: 'soc-briefing', version: 1, input: { article_id: 23 } }, base_version: 1, latest_version: 1 }
    sessionStorage.setItem('library-assistant-started', JSON.stringify({ 20: 0 })) // Run clicked, page left before the answer
    fakeApi({
      'GET /api/worker': () => ({ status: 200, body: ALIVE }),
      'POST /api/assistant/messages': () => ({ status: 202, body: run('queued') }),
      'GET /api/workflow-runs/42': () => ({ status: 200, body: run('failed') }),
      'GET /api/drafts?run_id=42': () => ({ status: 200, body: [proposal] }),
    })
    const user = userEvent.setup()
    render(<AssistantPage onNavigate={vi.fn()} pollMs={5} />)
    await user.type(screen.getByLabelText('Message'), 'Brief 23')
    await user.click(screen.getByRole('button', { name: 'Send' }))

    const proposed = await screen.findByRole('region', { name: 'Proposed runs' })
    expect(within(proposed).getByText('It proposed 1 run before it stopped: check each before you start it')).toBeInTheDocument()
    expect(within(proposed).queryByRole('button', { name: 'Start run of SOC briefing' })).not.toBeInTheDocument()
    expect(within(proposed).getByRole('link', { name: 'Start sent: see its runs' })).toHaveAttribute(
      'href', '/library/workflows/soc-briefing/versions/1')
  })

  it('says why a proposed run could not start', async () => {
    fakeApi({
      'GET /api/worker': () => ({ status: 200, body: ALIVE }),
      'POST /api/assistant/messages': () => ({ status: 202, body: run('queued') }),
      'GET /api/workflow-runs/42': () => ({ status: 200, body: run('succeeded', { reply: 'Proposed one.' }) }),
      'GET /api/drafts?run_id=42': () => ({ status: 200, body: [{
        ...draft, id: 20, kind: 'run_request', slug: 'soc-briefing', name: 'SOC briefing',
        document: { kind: 'run_request', workflow: 'soc-briefing', version: 1, input: { article_id: 23 } }, base_version: 1, latest_version: 1 }] }),
      'POST /api/workflows/soc-briefing/runs': () => ({ status: 409, body: { detail: { errors: [
        "Version 1 of 'soc-briefing' no longer fits the current skills or tools; save a corrected version to run it."] } } }),
    })
    const user = userEvent.setup()
    render(<AssistantPage onNavigate={vi.fn()} pollMs={5} />)
    await user.type(screen.getByLabelText('Message'), 'Brief 23')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await user.click(await screen.findByRole('button', { name: 'Start run of SOC briefing' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(/Not started: .*no longer fits/)
    expect(screen.getByRole('button', { name: 'Start run of SOC briefing' })).toBeEnabled()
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

describe('A tool request', () => {
  const request: Draft = {
    id: 13, kind: 'tool_request', slug: 'domain_reputation', name: 'domain_reputation', note: 'For a domain-check workflow.',
    author: 'local', run_id: 42, created_at: '2026-12-04T10:00:00Z', base_version: null, latest_version: null,
    document: {
      kind: 'tool_request', name: 'domain_reputation', purpose: 'Looks one domain up in the reputation service.',
      input_schema: { type: 'object', required: ['domain'], properties: { domain: { type: 'string', maxLength: 253 } } },
      output_schema: { type: 'object', required: ['verdict'], properties: { verdict: { type: 'string' } } },
      example: { input: { domain: 'example.test' }, output: { verdict: 'clean' } },
      considered: [{ tool: 'get_article', why_not: 'Reads an article; looks nothing up.' }],
      reaches: "The reputation service's API, with a key.", writes: false,
    },
  }
  const counts = { 'GET /api/rules/counts': () => ({ status: 200, body: { pending_review: 0, approved: 0, rejected: 0 } }) }

  it('is listed under the reply that filed it and opens on its own page, not in the editor', async () => {
    fakeApi({
      'GET /api/worker': () => ({ status: 200, body: ALIVE }),
      'POST /api/assistant/messages': () => ({ status: 202, body: run('queued') }),
      'GET /api/workflow-runs/42': () => ({ status: 200, body: run('succeeded', { reply: 'Filed a request.', needs_answer: false }) }),
      'GET /api/drafts?run_id=42': () => ({ status: 200, body: [request] }),
    })
    const user = userEvent.setup()
    render(<AssistantPage onNavigate={() => {}} pollMs={5} />)

    await user.type(screen.getByLabelText('Message'), 'Check the domains in an article')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    const drafts = await screen.findByRole('region', { name: 'Tool requests' })
    expect(within(drafts).getByText('Tool requests filed (1)')).toBeInTheDocument()
    expect(within(drafts).getByText('Tool request')).toBeInTheDocument()
    expect(within(drafts).getByText(/For a developer to build; nothing can use it yet/)).toBeInTheDocument()
    expect(within(drafts).getByRole('link', { name: 'Open request' })).toHaveAttribute('href', '/library/tool-requests/13')
    expect(within(drafts).queryByRole('link', { name: 'Open in editor' })).not.toBeInTheDocument()
  })

  it('shows the whole specification and says the tool does not exist until one of that name is registered', async () => {
    let tools: { name: string }[] = [{ name: 'get_article' }]
    fakeApi({
      ...counts,
      'GET /api/drafts/13': () => ({ status: 200, body: request }),
      'GET /api/tools': () => ({ status: 200, body: tools }),
    })
    window.history.pushState(null, '', '/library/tool-requests/13')
    const { unmount } = render(<App />)

    expect(await screen.findByRole('heading', { name: 'Tool request: domain_reputation' })).toBeInTheDocument()
    expect(screen.getByText('This tool does not exist yet.')).toBeInTheDocument()
    expect(screen.getByText('Looks one domain up in the reputation service.')).toBeInTheDocument()
    expect(screen.getByText("The reputation service's API, with a key.")).toBeInTheDocument()
    expect(screen.getByText('No: it only reads.')).toBeInTheDocument()
    expect(screen.getByText('domain')).toBeInTheDocument()
    expect(screen.getByLabelText('Example output')).toHaveTextContent('"verdict": "clean"')
    expect(screen.getByText('Reads an article; looks nothing up.')).toBeInTheDocument()
    expect(screen.getByText('For a domain-check workflow.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'run #42' })).toHaveAttribute('href', '/workflow-runs/42')
    // The copy travels without this page, so it carries where the request came from and that a model wrote it.
    const user = userEvent.setup()
    const written = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue()
    await user.click(screen.getByRole('button', { name: 'Copy JSON' }))
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
    expect(JSON.parse(written.mock.calls[0][0])).toMatchObject({
      written_by: 'library assistant (model-written: review before building)', request_id: 13, requested_by: 'local',
      run_id: 42, note: 'For a domain-check workflow.', name: 'domain_reputation', writes: false,
    })

    unmount()
    tools = [{ name: 'domain_reputation' }]
    render(<App />)
    expect(await screen.findByText(/is registered now/)).toBeInTheDocument()
    expect(screen.queryByText('This tool does not exist yet.')).not.toBeInTheDocument()
  })

  it('says when it could not check for the tool, and reads a request that is not shaped as expected', async () => {
    fakeApi({
      ...counts,
      'GET /api/drafts/13': () => ({ status: 200, body: { ...request, note: '', document: { kind: 'tool_request', considered: 'none', example: 'x' } } }),
      'GET /api/tools': () => ({ status: 500, body: { detail: 'down' } }),
    })
    window.history.pushState(null, '', '/library/tool-requests/13')
    render(<App />)

    expect(await screen.findByText(/Could not check whether a tool of this name is registered/)).toBeInTheDocument()
    expect(screen.queryByText(/does not exist yet/)).not.toBeInTheDocument()
    expect(screen.getAllByText('Not stated')).toHaveLength(3) // purpose, reach, and whether it writes: never assumed
    expect(screen.getByText('None listed.')).toBeInTheDocument()
  })

  it('is never opened as a definition, and a definition draft is never shown as a request', async () => {
    fakeApi({
      ...counts,
      'GET /api/drafts/13': () => ({ status: 200, body: request }),
      'GET /api/drafts/12': () => ({ status: 200, body: draft }),
    })
    window.history.pushState(null, '', '/library/new/skill?draft=13')
    const { unmount } = render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent("draft #13 is the tool_request 'domain_reputation', not this one.")

    unmount()
    window.history.pushState(null, '', '/library/tool-requests/12')
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent("Draft #12 is the workflow 'title-list', not a tool request.")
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
    expect(screen.queryByText(/switches it on/)).not.toBeInTheDocument() // run by hand: saving starts nothing
    expect(screen.getByLabelText('Definition (JSON)')).toHaveValue(JSON.stringify(DOCUMENT, null, 2))
    // What it changes is in view, not behind a click.
    const changes = screen.getByText(/^Changes from version 4: 1 line added, 1 removed/).closest('details')!
    expect(changes).toHaveAttribute('open')
    expect(changes.querySelector('ins')).toHaveTextContent('"description"')
    // The draft is an unsaved edit: leaving asks first.
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    await user.click(screen.getByRole('link', { name: 'Library' }))
    expect(confirm).toHaveBeenCalledWith('Leave without saving draft #12?')
    expect(window.location.pathname).toBe('/library/workflows/title-list/edit')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(api.calls.find((call) => call.route.startsWith('PUT'))?.body).toEqual(DOCUMENT)
    // Saved: the editor goes on over the new version, at its own URL, in place of the draft's.
    expect(window.location.pathname + window.location.search).toBe('/library/workflows/title-list/edit?view=json') // in the view it was opened in
    expect(await screen.findByText(/^Saved as version/)).toBeInTheDocument()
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

  it('shows what saving a skill draft approves: its model, its limits and each tool it may call', async () => {
    const skill = {
      slug: 'triage', name: 'Triage', description: 'Finds rules.', model_tier: 'strong', instructions: 'Find the rules.',
      allowed_tools: ['catalog_candidates', 'save_draft', 'send_email', 'get_article'],
      limits: { max_output_tokens: 4000, max_turns: 6, max_step_tokens: 120000 },
      input_schema: { type: 'object', required: ['behaviour'], properties: { behaviour: { type: 'string', maxLength: 500 } } },
      output_schema: { type: 'object', required: ['rules'], properties: { rules: { type: 'array', items: { type: 'string' } } } },
    }
    const tool = (name: string, description: string, for_agents = true) => ({ name, description, for_agents, input_schema: {}, output_schema: {} })
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: { pending_review: 0, approved: 0, rejected: 0 } }),
      'GET /api/drafts/12': () => ({ status: 200, body: { ...draft, kind: 'skill', slug: 'triage', document: skill, base_version: null, latest_version: null } }),
      'GET /api/tools': () => ({ status: 200, body: [
        tool('catalog_candidates', 'Searches the detection catalog.'),
        tool('save_draft', 'Saves a definition as a draft.'),
        tool('get_article', 'Reads one article.', false),
      ] }),
    })
    const user = userEvent.setup()
    window.history.pushState(null, '', '/library/new/skill?draft=12&view=json')
    render(<App />)

    const approves = await screen.findByRole('region', { name: 'What saving approves' })
    expect(within(approves).getByText(/strong model, up to 4,000 output tokens per turn/)).toBeInTheDocument()
    expect(within(approves).getByText(/An agent: .* up to 6 turns and 120,000 tokens a step/)).toBeInTheDocument()
    expect(within(approves).getByText('May call (4)')).toBeInTheDocument()
    expect(await within(approves).findByText('Searches the detection catalog.')).toBeInTheDocument()
    expect(within(approves).getByText('Saves a definition as a draft.')).toBeInTheDocument()
    expect(within(approves).getByText('Not a registered tool: saving will be refused.')).toBeInTheDocument()
    expect(within(approves).getByText(/Not available to agents/)).toBeInTheDocument()
    expect(within(approves).getByText('behaviour')).toBeInTheDocument()
    expect(within(approves).getByText(/15 characters, in the Instructions box/)).toBeInTheDocument()

    // It reads the editor, so removing the tools before saving shows as one model call.
    const json = screen.getByLabelText('Everything else (JSON)')
    const { instructions: _instructions, allowed_tools: _tools, ...rest } = skill
    await user.clear(json)
    expect(within(approves).getByText(/can't be shown until the JSON is an object that parses/)).toBeInTheDocument()
    await user.click(json)
    await user.paste(JSON.stringify(rest))
    expect(within(approves).getByText('One model call. It calls no tools.')).toBeInTheDocument()
  })

  it('warns that saving a draft with a schedule or new-article trigger switches it on', async () => {
    const scheduled = { ...DOCUMENT, trigger: { type: 'schedule', daily_at: '06:00', input: {} } }
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: { pending_review: 0, approved: 0, rejected: 0 } }),
      'GET /api/drafts/12': () => ({ status: 200, body: { ...draft, document: scheduled, base_version: null, latest_version: null } }),
    })
    window.history.pushState(null, '', '/library/new/workflow?draft=12&view=json')
    render(<App />)

    const warning = await screen.findByText('Saving this draft switches it on.')
    expect(warning.parentElement).toHaveTextContent(
      'Runs every day at 06:00 UTC. If it runs today and a time has already passed, the run for the latest one starts as soon as a worker picks it up, unless it already ran for that time today.')
    expect(warning.parentElement).toHaveTextContent('Each has a budget of 1,000 tokens')

    // Text that parses but is no document says nothing about triggers, and the edit is still there to fix.
    const user = userEvent.setup()
    const json = screen.getByLabelText('Definition (JSON)')
    await user.clear(json)
    await user.type(json, 'null')
    expect(screen.queryByText(/switches it on/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save' })).toBeInTheDocument()
    await user.clear(json)
    await user.click(json)
    await user.paste(JSON.stringify({ ...DOCUMENT, trigger: { type: 'new_article', input: 'article_id' } }))
    expect(screen.getByText('Saving this draft switches it on.').parentElement).toHaveTextContent(
      'Runs for each new article that passes the priority gate.')
  })

  it('says to save the skills drafted with a workflow first, and links each in a new tab', async () => {
    const uses = {
      ...DOCUMENT,
      steps: [
        ...DOCUMENT.steps,
        { id: 'sum', type: 'skill', skill: 'summarise', input: {} },
        { id: 'each', type: 'for_each', items: '$input.x', steps: [{ id: 'c', type: 'skill', skill: 'classify', input: {} }] },
        { id: 'rw', type: 'skill', skill: 'reword', input: {} },
      ],
    }
    const skill = (over: Partial<Draft>): Draft => ({
      ...draft, id: 11, kind: 'skill', slug: 'summarise', name: 'Summarise', document: {}, base_version: null,
      latest_version: null, ...over,
    })
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: { pending_review: 0, approved: 0, rejected: 0 } }),
      'GET /api/drafts/12': () => ({ status: 200, body: { ...draft, document: uses, base_version: null, latest_version: null } }),
      'GET /api/drafts?run_id=42': () => ({
        status: 200,
        body: [
          skill({ id: 8 }), // superseded by #11 in the same run
          skill({ id: 9, slug: 'reword', base_version: 1, latest_version: 2 }), // saved since
          skill({ id: 10, slug: 'unused' }),
          skill({}),
          skill({ id: 7, slug: 'classify', base_version: 4, latest_version: 4 }),
          draft,
          skill({ id: 13 }), // made after the workflow draft
        ],
      }),
    })
    window.history.pushState(null, '', '/library/new/workflow?draft=12&view=json')
    render(<App />)

    const notice = (await screen.findByText('Save its skills first.')).closest('[role="note"]') as HTMLElement
    const links = within(notice).getAllByRole('link')
    expect(links.map((link) => link.textContent)).toEqual(['Skill draft #7: classify', 'Skill draft #11: summarise'])
    expect(links[1]).toHaveAttribute('href', '/library/new/skill?draft=11')
    expect(links[1]).toHaveAttribute('target', '_blank')
    const items = within(notice).getAllByRole('listitem')
    expect(items[0]).toHaveTextContent('a change to version 4: saved before it, this workflow runs version 4')
    expect(items[1]).toHaveTextContent('a new skill: saving this workflow is refused until it is saved')
  })

  it('says when saving a draft would switch a scheduled workflow off, or keep it as it is', async () => {
    const trigger = { type: 'schedule', daily_at: '06:00', input: {} }
    const latest = { slug: 'title-list', name: 'Title list', version: 3, author: 'local', created_at: '2026-12-04T10:00:00Z',
      document: { ...DOCUMENT, trigger } }
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: { pending_review: 0, approved: 0, rejected: 0 } }),
      'GET /api/drafts/12': () => ({ status: 200, body: { ...draft, document: { ...DOCUMENT, trigger: { type: 'manual' } } } }),
      'GET /api/workflows/title-list': () => ({ status: 200, body: latest }),
      'GET /api/workflows/title-list/versions': () => ({ status: 200, body: [{ version: 3 }] }),
    })
    const user = userEvent.setup()
    window.history.pushState(null, '', '/library/workflows/title-list/edit?draft=12&view=json')
    render(<App />)

    const warning = await screen.findByText('Saving this draft switches the workflow off.')
    expect(warning.parentElement).toHaveTextContent('Version 3 starts by itself (Runs every day at 06:00 UTC.)')
    const json = screen.getByLabelText('Definition (JSON)')
    await user.clear(json)
    await user.click(json)
    await user.paste(JSON.stringify({ ...DOCUMENT, trigger }))
    expect(screen.getByText(/already starts by itself, and saving keeps that/)).toBeInTheDocument()
    expect(screen.queryByText(/switches/)).not.toBeInTheDocument()

    // The same schedule written another way (a one-item list, all seven days, keys reordered) is still the same.
    await user.clear(json)
    await user.click(json)
    await user.paste(JSON.stringify({ ...DOCUMENT, trigger: {
      input: {}, days: ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'], daily_at: ['06:00'], type: 'schedule' } }))
    expect(screen.getByText(/already starts by itself, and saving keeps that/)).toBeInTheDocument()

    // A half-edited schedule never takes the page down.
    await user.clear(json)
    await user.click(json)
    await user.paste(JSON.stringify({ ...DOCUMENT, trigger: { type: 'schedule', daily_at: 7, days: true, input: {} } }))
    expect(screen.getByText(/Saving this draft changes what starts the workflow/)).toBeInTheDocument()
    expect(screen.getByLabelText('Definition (JSON)')).toBeInTheDocument()
  })

  it('says when the tools of a skill draft could not be checked, and keeps the panel to drafts', async () => {
    const skill = { slug: 'triage', name: 'Triage', instructions: 'Find the rules.', allowed_tools: ['catalog_candidates'],
      limits: { max_turns: 6, max_step_tokens: 120000 } }
    const saved = { slug: 'triage', name: 'Triage', version: 2, author: 'local', created_at: '2026-12-04T10:00:00Z', document: skill }
    let fail = true
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: { pending_review: 0, approved: 0, rejected: 0 } }),
      'GET /api/drafts/12': () => ({ status: 200, body: { ...draft, kind: 'skill', slug: 'triage', document: skill, base_version: 2, latest_version: 2 } }),
      'GET /api/skills/triage': () => ({ status: 200, body: saved }),
      'GET /api/skills/triage/versions': () => ({ status: 200, body: [{ version: 2 }] }),
      'GET /api/tools': () =>
        fail
          ? { status: 500, body: { detail: 'down' } }
          : { status: 200, body: [{ name: 'catalog_candidates', description: 'Searches the detection catalog.', for_agents: true, input_schema: {}, output_schema: {} }] },
    })
    const user = userEvent.setup()
    window.history.pushState(null, '', '/library/skills/triage/edit?draft=12')
    const { unmount } = render(<App />)

    const approves = await screen.findByRole('region', { name: 'What saving approves' })
    expect(within(approves).getByText(/Workflows that already use this skill run this version from their next run/)).toBeInTheDocument()
    expect(await within(approves).findByRole('alert')).toHaveTextContent('these names are unchecked')
    fail = false
    await user.click(within(approves).getByRole('button', { name: 'Try again' }))
    expect(await within(approves).findByText('Searches the detection catalog.')).toBeInTheDocument()
    expect(within(approves).queryByRole('alert')).not.toBeInTheDocument()

    // A person's own edit of the same skill has no such panel.
    unmount()
    window.history.pushState(null, '', '/library/skills/triage/edit')
    render(<App />)
    expect(await screen.findByLabelText('Instructions')).toHaveValue('Find the rules.')
    expect(screen.queryByRole('region', { name: 'What saving approves' })).not.toBeInTheDocument()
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
