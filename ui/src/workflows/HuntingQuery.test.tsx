import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import type { HuntingExplanation, HuntingQueryVersion } from '../api'
import { fakeApi } from '../test/fakeApi'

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
  agents_can_call: false, latest_version: 2, used_by: { workflows: ['host-hunt'], skills: [] },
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
