import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import type { Draft, HuntingExplanation, HuntingQueryVersion } from '../api'
import { fakeApi } from '../test/fakeApi'
import { AssistantPage } from './AssistantPage'

afterEach(() => {
  window.history.pushState(null, '', '/')
  vi.restoreAllMocks()
})

const counts = { pending_review: 0, approved: 0, rejected: 0 }
const body = 'DeviceProcessEvents\n| where DeviceName =~ host\n| project Timestamp, FileName, Statuz'
const document = {
  name: 'by_host', description: 'Process starts on one device.', platform: 'defender', query: body,
  lookback_hours: 24,
  input_schema: { type: 'object', required: ['host'], properties: { host: { type: 'string', maxLength: 50 } } },
}
const explanation: HuntingExplanation = {
  platform: 'defender', platform_name: 'Microsoft Defender XDR',
  sent: `let host = <host>;\n${body}\n| take 201`,
  inputs: [{ name: 'host', type: 'string', description: 'The device name.',
             constraints: 'at most 50 characters, with no control or line-breaking character',
             literal: 'a KQL verbatim string, @"…", each " doubled' }],
  tables: [{ name: 'DeviceProcessEvents', collected: false }],
  columns: ['DeviceName', 'Timestamp', 'FileName'],
  warnings: ['query: Statuz is not a column of DeviceProcessEvents in the Defender XDR catalog (a 2024 snapshot); check the name'],
  lookback_hours: 24, limit: null, row_cap: 200,
  rows: 'Returns at most 200 rows and the first 50 columns.', timeout_seconds: 60,
  notices: ['Runs against the live Microsoft Defender XDR tenant each time a workflow step calls it, and uses its query quota.'],
  agents_can_call: false, latest_version: 2, used_by: { workflows: ['host-hunt'], skills: [] }, inputs_changed: false,
}
const saved = (version: number, hidden = false, doc: Record<string, unknown> = document): HuntingQueryVersion => ({
  name: 'by_host', hidden_by_built_in_tool: hidden, version, author: 'local', created_at: '2026-12-08T10:00:00Z',
  document: doc,
})
const versions = [{ version: 2, author: 'local', created_at: '2026-12-08T10:00:00Z' },
                  { version: 1, author: 'local', created_at: '2026-12-07T10:00:00Z' }]

function open(path: string) {
  window.history.pushState(null, '', path)
  return render(<App />)
}

describe('Hunting queries in the library', () => {
  it('lists saved queries with their platform and opens one on the text it sends', async () => {
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/workflows': () => ({ status: 200, body: [] }),
      'GET /api/skills': () => ({ status: 200, body: [] }),
      'GET /api/data-queries': () => ({ status: 200, body: [] }),
      'GET /api/hunting-queries': () => ({ status: 200, body: [
        { name: 'by_host', hidden_by_built_in_tool: false, description: document.description, platform: 'defender',
          latest_version: 2, author: 'local', updated_at: '2026-12-08T10:00:00Z' },
        { name: 'xql_hosts', hidden_by_built_in_tool: false, description: 'Hosts in xdr_data.', platform: 'xsiam',
          latest_version: 1, author: 'local', updated_at: '2026-12-08T09:00:00Z' }] }),
      'GET /api/hunting-queries/by_host': () => ({ status: 200, body: saved(2) }),
      'GET /api/hunting-queries/by_host/versions': () => ({ status: 200, body: versions }),
      'POST /api/hunting-queries/by_host/validate': () => ({ status: 200, body: { errors: [], explanation } }),
    })
    const user = userEvent.setup()
    open('/library')

    expect(await screen.findByRole('heading', { name: 'Hunting queries (2)' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'by_host' }).closest('tr')).toHaveTextContent('Defender XDR')
    expect(screen.getByRole('link', { name: 'xql_hosts' }).closest('tr')).toHaveTextContent('XSIAM')
    await user.type(screen.getByLabelText('Filter'), 'xsiam')
    expect(screen.queryByRole('link', { name: 'by_host' })).not.toBeInTheDocument()
    await user.clear(screen.getByLabelText('Filter'))

    await user.click(screen.getByRole('link', { name: 'by_host' }))
    expect(window.location.pathname).toBe('/library/hunting-queries/by_host')
    expect(await screen.findByText(/agents can't call it\.$/)).toBeInTheDocument()
    const panel = await screen.findByRole('region', { name: 'What it sends and reads' })
    const sent = await within(panel).findByText(/let host = <host>;/)
    expect(sent.tagName).toBe('PRE')
    expect(sent.textContent).toBe(explanation.sent)
    expect(within(panel).getByText(/Statuz is not a column of DeviceProcessEvents/).textContent).not.toMatch(/^query: /)
    expect(within(panel).getByText(/Not collected here \(not in TELEMETRY_TABLES\)/)).toBeInTheDocument()
    expect(within(panel).getByText(/Written as a KQL verbatim string/)).toBeInTheDocument()
    expect(within(panel).getByText(/Only a workflow's fixed step; agents can't call it\./)).toBeInTheDocument()
    expect(within(panel).getByRole('link', { name: 'host-hunt' })).toHaveAttribute('href', '/library/workflows/host-hunt')
    expect(screen.getByText(/Hunting query · Microsoft Defender XDR · last 24 h · v2 \(latest\)/)).toBeInTheDocument()
    // the text sent comes before the facts a reviewer reads after it
    const facts = within(panel).getByText('Inputs')
    expect(sent.compareDocumentPosition(facts) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('says when a stored version no longer passes the checks, and shows its JSON and history', async () => {
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/hunting-queries/by_host/versions/1': () => ({ status: 200, body: saved(1) }),
      'GET /api/hunting-queries/by_host/versions': () => ({ status: 200, body: versions }),
      'POST /api/hunting-queries/by_host/validate': () => ({
        status: 422, body: { detail: { errors: ['lookback_hours: at most 24 hours'] } } }),
    })
    const user = userEvent.setup()
    open('/library/hunting-queries/by_host/versions/1')

    expect(await screen.findByText(/no longer passes the platform's checks, so it isn't sent/)).toBeInTheDocument()
    expect(screen.getByText('lookback_hours: at most 24 hours')).toBeInTheDocument()
    expect(screen.getByText(/You're viewing version 1 of 2/)).toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: 'History' }))
    expect(window.location.search).toBe('?view=history')
    await user.click(screen.getByRole('link', { name: 'JSON' }))
    expect(await screen.findByText(/"lookback_hours": 24/)).toBeInTheDocument()
  })

  it('shows an XSIAM query without the telemetry inventory and with no inputs', async () => {
    const xql = { ...explanation, platform: 'xsiam' as const, platform_name: 'Cortex XSIAM',
                  sent: 'dataset = xdr_data\n| fields agent_hostname\n| limit 201', inputs: [], warnings: [],
                  tables: [{ name: 'xdr_data', collected: null }], columns: ['agent_hostname'] }
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/hunting-queries/by_host': () => ({ status: 200, body: saved(2, false, { ...document, platform: 'xsiam' }) }),
      'GET /api/hunting-queries/by_host/versions': () => ({ status: 200, body: versions }),
      'POST /api/hunting-queries/by_host/validate': () => ({ status: 200, body: { errors: [], explanation: xql } }),
    })
    open('/library/hunting-queries/by_host')

    const panel = await screen.findByRole('region', { name: 'What it sends and reads' })
    expect(await within(panel).findByText('None: the text is sent as it is.')).toBeInTheDocument()
    expect(within(panel).queryByText(/Not collected here/)).not.toBeInTheDocument()
    expect(within(panel).queryByText(/things? to check in the text/)).not.toBeInTheDocument()
    expect(screen.getByText(/Hunting query · Cortex XSIAM/)).toBeInTheDocument()
  })
})

describe('Hunting query editor', () => {
  const routes = (extra: Record<string, (body: unknown) => { status: number; body: unknown }> = {}) => ({
    'GET /api/rules/counts': () => ({ status: 200, body: counts }),
    'POST /api/hunting-queries/new_hunt/validate': (sent: unknown) => {
      const query = String((sent as { query?: string }).query ?? '')
      return { status: 200, body: { errors: [], explanation: {
        ...explanation, latest_version: null, used_by: { workflows: [], skills: [] },
        warnings: query.includes('Statuz') ? explanation.warnings : [] } } }
    },
    'GET /api/hunting-queries/new_hunt': () => ({ status: 404, body: { detail: 'Not found' } }),
    ...extra,
  })

  it('checks the form as you type and saves the query as one multi-line field', async () => {
    const api = fakeApi(routes({
      'PUT /api/hunting-queries/new_hunt': (sent) => ({ status: 201, body: { ...saved(1), name: 'new_hunt', document: sent } }),
      'GET /api/hunting-queries/new_hunt/versions': () => ({ status: 200, body: [versions[1]] }),
    }))
    const user = userEvent.setup()
    open('/library/new/hunting-query')

    await user.type(await screen.findByLabelText('Name'), 'new_hunt')
    const query = screen.getByLabelText('Query (KQL)')
    expect(query).toHaveAttribute('wrap', 'off')
    await user.type(query, '{Enter}| project Statuz')
    const approval = screen.getByRole('region', { name: 'What saving approves' })
    expect(await within(approval).findByText(/Statuz is not a column/)).toBeInTheDocument()
    expect(query).toHaveFocus() // the live check never moves focus
    expect(within(approval).getByText(/Text sent: your query, with the input lines ahead/)).toBeInTheDocument()

    // A page with routes for the saved query, as the save navigates there
    api.calls.length = 0
    await user.click(screen.getByRole('button', { name: 'Save' }))

    const put = api.calls.find((call) => call.route === 'PUT /api/hunting-queries/new_hunt')!
    expect(put.body).toEqual({
      name: 'new_hunt', description: 'Process starts on one device in the last day.', platform: 'defender',
      query: 'DeviceProcessEvents\n| where DeviceName =~ host\n| project Timestamp, DeviceName, FileName, ProcessCommandLine\n| project Statuz',
      lookback_hours: 24,
      input_schema: { type: 'object', required: ['host'], properties: { host: { type: 'string', maxLength: 100 } } },
    })
  })

  it('puts the problems of a refused save under their fields and keeps the edit', async () => {
    fakeApi(routes({
      'PUT /api/hunting-queries/new_hunt': () => ({ status: 422, body: { detail: { errors: [
        'input_schema.properties.host: a string needs a maxLength of at most 1,000, or an enum',
        'lookback_hours: at most 720 hours',
      ] } } }),
    }))
    const user = userEvent.setup()
    open('/library/new/hunting-query')

    await user.type(await screen.findByLabelText('Name'), 'new_hunt')
    await user.clear(screen.getByLabelText('Lookback (hours)'))
    await user.type(screen.getByLabelText('Lookback (hours)'), '9000')
    await user.click(screen.getByRole('button', { name: 'Save' }))

    const heading = await screen.findByRole('heading', { name: '2 problems. Nothing was saved.' })
    expect(heading).toHaveFocus()
    expect(screen.getByLabelText('Inputs (JSON Schema)')).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByText('Problem: properties.host: a string needs a maxLength of at most 1,000, or an enum')).toBeInTheDocument()
    expect(screen.getByLabelText('Lookback (hours)')).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByText('Problem: at most 720 hours')).toBeInTheDocument()
    expect(screen.getByLabelText('Lookback (hours)')).toHaveValue(9000)
    expect(screen.getByRole('button', { name: /Inputs line \d+/ })).toBeInTheDocument()
  })

  it('edits a saved query, names a key the form has no field for, and puts a change of inputs first', async () => {
    const stored = { ...document, note: 'kept' }
    let refuse = true
    const api = fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/hunting-queries/by_host': () => ({ status: 200, body: saved(2, false, stored) }),
      'GET /api/hunting-queries/by_host/versions': () => ({ status: 200, body: versions }),
      'POST /api/hunting-queries/by_host/validate': () => ({ status: 200, body: { errors: [], explanation: {
        ...explanation, inputs_changed: true,
        notices: [...explanation.notices, "This changes the query's inputs. host-hunt call it and get the new inputs from their next run; a call that doesn't pass them fails."] } } }),
      'PUT /api/hunting-queries/by_host': (sent) => refuse
        ? { status: 422, body: { detail: { errors: ['note: Extra inputs are not permitted'] } } }
        : { status: 201, body: saved(3, false, sent as Record<string, unknown>) },
    })
    const user = userEvent.setup()
    open('/library/hunting-queries/by_host')

    await user.click(await screen.findByRole('link', { name: 'Edit' }))
    expect(window.location.pathname).toBe('/library/hunting-queries/by_host/edit')
    expect(await screen.findByRole('heading', { name: 'Editing by_host' })).toBeInTheDocument()
    expect(screen.queryByLabelText('Name')).not.toBeInTheDocument()
    const approval = screen.getByRole('region', { name: 'What saving approves' })
    const changed = await within(approval).findByText(/This changes the query's inputs\. host-hunt call it/, { selector: 'p.warning' })
    expect(changed.compareDocumentPosition(within(approval).getByText(/Saving makes version 3/)) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(within(approval).getAllByText(/This changes the query's inputs/)).toHaveLength(1)

    await user.type(screen.getByLabelText('Description'), ' Edited.')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('heading', { name: '1 problem. Nothing was saved.' })).toHaveFocus()
    expect(screen.getAllByText('Extra inputs are not permitted').length).toBeGreaterThan(0)

    refuse = false
    await user.click(screen.getByRole('button', { name: 'Remove note' }))
    await user.click(screen.getByRole('button', { name: 'Save' }))

    expect(await screen.findByText(/Saved as version 3/)).toBeInTheDocument()
    const puts = api.calls.filter((call) => call.route === 'PUT /api/hunting-queries/by_host')
    expect(puts[1].body).toEqual({ ...document, description: 'Process starts on one device. Edited.' })
  })

  it('offers no save for an untouched edit, nor after typing and deleting', async () => {
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/hunting-queries/by_host': () => ({ status: 200, body: saved(2) }),
      'GET /api/hunting-queries/by_host/versions': () => ({ status: 200, body: versions }),
      'POST /api/hunting-queries/by_host/validate': () => ({ status: 200, body: { errors: [], explanation } }),
    })
    const user = userEvent.setup()
    open('/library/hunting-queries/by_host/edit')

    const save = await screen.findByRole('button', { name: 'Save' })
    expect(save).toBeDisabled()
    expect(screen.getByText('No changes yet.')).toBeInTheDocument()
    await user.type(screen.getByLabelText('Description'), 'x')
    expect(save).toBeEnabled()
    await user.type(screen.getByLabelText('Description'), '{Backspace}')
    expect(save).toBeDisabled()
  })

  it('hides the inputs for XSIAM without losing them, and removes them when asked', async () => {
    const api = fakeApi(routes({
      'PUT /api/hunting-queries/new_hunt': (sent) => ({ status: 201, body: { ...saved(1), name: 'new_hunt', document: sent } }),
      'GET /api/hunting-queries/new_hunt/versions': () => ({ status: 200, body: [versions[1]] }),
    }))
    const user = userEvent.setup()
    open('/library/new/hunting-query')

    await user.type(await screen.findByLabelText('Name'), 'new_hunt')
    await user.selectOptions(screen.getByLabelText('Platform'), 'xsiam')
    expect(screen.getByLabelText('Query (XQL)')).toBeInTheDocument()
    expect(screen.getByText(/XSIAM queries take no inputs/)).toHaveTextContent(/Inputs written for Defender XDR are still here/)
    expect(screen.getByLabelText('Inputs (JSON Schema)')).not.toBeVisible()
    await user.selectOptions(screen.getByLabelText('Platform'), 'defender')
    expect(screen.getByLabelText('Inputs (JSON Schema)')).toHaveValue(
      JSON.stringify({ type: 'object', required: ['host'], properties: { host: { type: 'string', maxLength: 100 } } }, null, 2))

    await user.selectOptions(screen.getByLabelText('Platform'), 'xsiam')
    await user.click(screen.getByRole('button', { name: 'Remove the inputs' }))
    expect(screen.queryByRole('button', { name: 'Remove the inputs' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Save' }))

    const put = api.calls.find((call) => call.route === 'PUT /api/hunting-queries/new_hunt')!
    expect((put.body as { input_schema: unknown }).input_schema).toEqual({ type: 'object', properties: {} })
    expect((put.body as { platform: string }).platform).toBe('xsiam')
  })
})

describe('An assistant draft of a hunting query', () => {
  const draft = (overrides: Partial<Draft> = {}): Draft => ({
    id: 7, kind: 'hunting_query', slug: 'new_hunt', name: 'new_hunt', note: 'Process starts on the host an alert names.',
    author: 'local', run_id: 3, created_at: '2026-12-08T10:00:00Z', base_version: null, latest_version: null,
    document: { ...document, name: 'new_hunt' }, ...overrides,
  })

  it('opens a new query from the draft and saves exactly what was drafted', async () => {
    const api = fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/drafts/7': () => ({ status: 200, body: draft() }),
      'POST /api/hunting-queries/new_hunt/validate': () => ({ status: 200, body: { errors: [], explanation: {
        ...explanation, latest_version: null, used_by: { workflows: [], skills: [] } } } }),
      'GET /api/hunting-queries/new_hunt': () => ({ status: 404, body: { detail: 'Not found' } }),
      'PUT /api/hunting-queries/new_hunt': (sent) => ({ status: 201, body: { ...saved(1), name: 'new_hunt', document: sent } }),
    })
    const user = userEvent.setup()
    open('/library/new/hunting-query?draft=7')

    expect(await screen.findByText(/Draft #7 from the library assistant\. Not saved yet/)).toBeInTheDocument()
    expect(screen.getByText(/An assistant draft: read below what it sends/)).toBeInTheDocument()
    expect(screen.getByLabelText('Name')).toHaveValue('new_hunt')
    expect(screen.getByLabelText('Query (KQL)')).toHaveValue(body)
    const save = screen.getByRole('button', { name: 'Save' })
    expect(save).toBeEnabled() // a draft is unsaved work from the start
    await user.click(save)

    const put = api.calls.find((call) => call.route === 'PUT /api/hunting-queries/new_hunt')!
    expect(put.body).toEqual({ ...document, name: 'new_hunt' })
  })

  it('edits a query saved since the draft was made over its latest version', async () => {
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/drafts/7': () => ({ status: 200, body: draft({ slug: 'by_host', name: 'by_host', latest_version: 2,
                                                               document: { ...document, lookback_hours: 48 } }) }),
      'GET /api/hunting-queries/by_host': () => ({ status: 200, body: saved(2, false, { ...document, limit: null }) }),
      'GET /api/hunting-queries/by_host/versions': () => ({ status: 200, body: versions }),
      'POST /api/hunting-queries/by_host/validate': () => ({ status: 200, body: { errors: [], explanation } }),
    })
    open('/library/new/hunting-query?draft=7')

    expect(await screen.findByRole('heading', { name: 'Editing by_host' })).toBeInTheDocument()
    expect(window.location.pathname + window.location.search).toBe('/library/hunting-queries/by_host/edit?draft=7')
    expect(screen.getByText(/This hunting query was new when the draft was made/)).toBeInTheDocument()
    expect(screen.getByLabelText('Lookback (hours)')).toHaveValue(48)
    // Only the lookback: the stored version spells out its empty limit, which the form leaves out.
    const changes = screen.getByText('Changes from version 2: 1 line added, 1 removed').closest('details')!
    expect(changes).toHaveAttribute('open')
    expect(changes.querySelector('del')).toHaveTextContent('"lookback_hours": 24')
    expect(changes.querySelector('ins')).toHaveTextContent('"lookback_hours": 48')
  })

  it('is listed under the assistant reply and opens in the hunting query editor', async () => {
    fakeApi({
      'GET /api/worker': () => ({ status: 200, body: { alive: true, last_seen_at: null, queued: 0, running: 0, orphaned: 0 } }),
      'POST /api/assistant/messages': () => ({ status: 202, body: { id: 3, status: 'queued', steps: [] } }),
      'GET /api/workflow-runs/3': () => ({ status: 200, body: {
        id: 3, workflow: 'assistant', workflow_version: 1, status: 'succeeded', input: {}, queued_at: '2026-12-08T10:00:00Z',
        started_at: '2026-12-08T10:00:00Z', finished_at: '2026-12-08T10:00:09Z', current_step: 'reply', tokens_used: 9000,
        token_budget: 60000, error: null, rerun_of: null, skill_versions: {}, started_by: 'local', cancel_requested: false,
        steps: [{ step_id: 'reply', item_key: '', status: 'succeeded', output: { reply: 'Drafted new_hunt.', needs_answer: false },
          error: null, tokens_used: 9000, model: 'claude', reused_from: null, started_at: null, finished_at: null, trace: null }],
      } }),
      'GET /api/drafts?run_id=3': () => ({ status: 200, body: [draft(), draft({ id: 8, slug: 'by_host', name: 'by_host', base_version: 2, latest_version: 2 })] }),
    })
    const user = userEvent.setup()
    render(<AssistantPage onNavigate={() => {}} pollMs={5} />)

    await user.type(screen.getByLabelText('Message'), 'What ran on a host?')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    const drafts = await screen.findByRole('region', { name: 'Drafts' })
    expect(within(drafts).getAllByText('Hunting query')).toHaveLength(2)
    const [created, edited] = within(drafts).getAllByRole('link', { name: 'Open in editor' })
    expect(created).toHaveAttribute('href', '/library/new/hunting-query?draft=7')
    expect(edited).toHaveAttribute('href', '/library/hunting-queries/by_host/edit?draft=8')
    expect(within(drafts).getByRole('link', { name: 'v2' })).toHaveAttribute('href', '/library/hunting-queries/by_host/versions/2')
  })

  it('refuses a draft of another kind', async () => {
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/drafts/7': () => ({ status: 200, body: draft({ kind: 'data_query', slug: 'recent_rules' }) }),
    })
    open('/library/new/hunting-query?draft=7')

    expect(await screen.findByText(/draft #7 is the data query 'recent_rules', not this hunting query/)).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent(/^Draft #7 could not be loaded: /)
    expect(screen.getByRole('button', { name: 'Back' })).toBeInTheDocument()
  })

  it('refuses a draft of another hunting query opened under this one', async () => {
    fakeApi({
      'GET /api/rules/counts': () => ({ status: 200, body: counts }),
      'GET /api/drafts/7': () => ({ status: 200, body: draft() }), // new_hunt
    })
    open('/library/hunting-queries/by_host/edit?draft=7')

    expect(await screen.findByText(/draft #7 is the hunting query 'new_hunt', not this hunting query/)).toBeInTheDocument()
  })
})
