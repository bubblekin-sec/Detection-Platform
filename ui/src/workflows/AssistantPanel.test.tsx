import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { Draft, WorkflowRun } from '../api'
import { fakeApi } from '../test/fakeApi'
import { DefinitionEditor, type EditorView } from './DefinitionEditor'
import type { WorkflowDoc } from './definitions'

afterEach(() => {
  sessionStorage.clear()
  vi.restoreAllMocks()
})

const tool = (name: string) => ({
  name, description: `The ${name} tool.`, for_agents: false, data_query_version: null,
  input_schema: { type: 'object', properties: {} }, output_schema: { type: 'object', properties: {} },
})
const SAVED: WorkflowDoc = {
  slug: 'brief', name: 'Brief', description: 'Briefs.', trigger: { type: 'manual' }, inputs: [], limits: { token_budget: 1000 },
  steps: [
    { id: 'read', type: 'tool', tool: 'read_it', input: {} },
    { id: 'sum', type: 'tool', tool: 'sum_up', input: {} },
  ],
}
const PROPOSED: WorkflowDoc = {
  ...SAVED, trigger: { type: 'schedule', daily_at: '07:00', input: {} },
  steps: [...SAVED.steps!, { id: 'notify', type: 'tool', tool: 'tell', input: {} }],
}
const draft = (document = PROPOSED, extra: Partial<Draft> = {}): Draft => ({
  id: 12, kind: 'workflow', slug: 'brief', name: 'Brief', note: 'Tells the team at 07:00.', author: 'local', run_id: 42,
  created_at: '2026-12-10T10:00:00Z', document: document as Record<string, unknown>, base_version: 3, latest_version: 3, ...extra,
})

function run(status: WorkflowRun['status']): WorkflowRun {
  const done = status === 'succeeded'
  return {
    id: 42, workflow: 'assistant', workflow_version: 3, status, input: {}, queued_at: '2026-12-10T10:00:00Z', started_at: null,
    finished_at: null, current_step: 'reply', tokens_used: 100, token_budget: 250000, error: null, rerun_of: null,
    skill_versions: {}, started_by: 'local', cancel_requested: false,
    steps: done
      ? [{ step_id: 'reply', item_key: '', status, output: { reply: 'I added notify.', needs_answer: false }, error: null,
           tokens_used: 100, model: 'm', reused_from: null, trace: null, started_at: '2026-12-10T10:00:00Z', finished_at: null }]
      : [],
  }
}

/** The editor of `brief` v3, with the assistant's reply held back until `reply()`. */
function open(drafts: Draft[] = [draft()], slug: string | null = 'brief', extra: Parameters<typeof fakeApi>[0] = {}) {
  let replied = false
  const api = fakeApi({
    'GET /api/workflows/brief': () => ({
      status: 200, body: { slug: 'brief', name: 'Brief', version: 3, author: 'local', created_at: '2026-12-10T09:00:00Z', document: SAVED } }),
    'GET /api/workflows/brief/versions': () => ({ status: 200, body: [{ version: 3, author: 'local', created_at: '2026-12-10T09:00:00Z' }] }),
    'GET /api/tools': () => ({ status: 200, body: ['read_it', 'sum_up', 'tell'].map(tool) }),
    'GET /api/skills': () => ({ status: 200, body: [] }),
    'GET /api/assistant/usage': () => ({ status: 200, body: { limit: 60, left: 41 } }),
    'GET /api/worker': () => ({ status: 200, body: { alive: true, last_seen_at: null, queued: 0, running: 1, orphaned: 0 } }),
    'POST /api/assistant/messages': () => ({ status: 202, body: run('queued') }),
    'GET /api/workflow-runs/42': () => ({ status: 200, body: run(replied ? 'succeeded' : 'running') }),
    'GET /api/drafts?run_id=42': () => ({ status: 200, body: drafts }),
    'POST /api/workflows/brief/validate': () => ({ status: 200, body: { errors: [] } }),
    ...extra,
  })
  function Page() {
    const [view, setView] = useState<EditorView>('canvas')
    return (
      <DefinitionEditor kind="workflow" slug={slug} from={null} view={view} onViewChange={setView} onSaved={() => {}} onCancel={() => {}} pollMs={5} />
    )
  }
  render(<Page />)
  return { api, reply: () => { replied = true } }
}

async function ask(user: ReturnType<typeof userEvent.setup>, text: string) {
  await user.click(await screen.findByRole('button', { name: /^Assistant/ }))
  await user.type(screen.getByLabelText('Message'), text)
  await user.click(screen.getByRole('button', { name: 'Send' }))
}

const step = (name: RegExp) => screen.findByRole('group', { name })
async function shownText(user: ReturnType<typeof userEvent.setup>): Promise<WorkflowDoc> {
  await user.click(screen.getByRole('link', { name: 'JSON' }))
  const text = (screen.getByLabelText('Definition (JSON)') as HTMLTextAreaElement).value
  await user.click(screen.getByRole('link', { name: 'Canvas' }))
  return JSON.parse(text) as WorkflowDoc
}

describe('The assistant beside the canvas', () => {
  it('is sent the open workflow, and its change is previewed, applied as one edit and undone', async () => {
    const { api, reply } = open()
    const user = userEvent.setup()
    ;(await step(/sum/)).focus()
    await user.keyboard('{Enter}')
    await ask(user, 'Tell the team every morning')

    expect(screen.getByText(/41 of 60 messages left today\./)).toBeInTheDocument()
    expect(api.calls.find((call) => call.route === 'POST /api/assistant/messages')?.body).toEqual({
      message: 'Tell the team every morning', conversation: [],
      editing: { document: JSON.stringify(SAVED, null, 2), selected_step: 'sum', problems: [] },
    })
    reply()

    const card = await screen.findByRole('region', { name: 'Proposed change' })
    expect(card).toHaveTextContent('Not applied')
    expect(card).toHaveTextContent('Adds notify')
    expect(card).toHaveTextContent("Changes the workflow's trigger")
    expect(card).toHaveTextContent('Runs every day at 07:00 UTC.') // a change that starts runs is said before applying
    expect(screen.getByText('The assistant replied.')).toBeInTheDocument()

    await user.click(within(card).getByRole('button', { name: 'Preview on canvas' }))
    expect(screen.getByText('Showing the proposed change. Not applied.')).toBeInTheDocument()
    expect(await step(/^Added\. .*notify/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Add a step/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Back to mine' }))
    expect(await shownText(user)).toEqual(SAVED)

    await user.click(within(screen.getByRole('region', { name: 'Proposed change' })).getByRole('button', { name: 'Apply' }))
    expect(await screen.findByText('Applied the proposed change. No problems; not saved yet.')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Proposed change' })).toHaveTextContent('On the canvas, not saved')
    // What a draft's approval shows is still shown before Save.
    expect(screen.getByText(/^Changes from version 3:/).closest('details')).toHaveAttribute('open')
    expect(screen.getByText('Saving this draft switches it on.')).toBeInTheDocument()
    expect(await shownText(user)).toEqual(PROPOSED)
    expect(api.calls.some((call) => call.route.startsWith('PUT'))).toBe(false)

    await user.click(screen.getByRole('button', { name: 'Undo' }))
    expect(await shownText(user)).toEqual(SAVED)
    expect(within(screen.getByRole('region', { name: 'Proposed change' })).getByRole('button', { name: 'Apply' })).toBeInTheDocument()
  })

  it('leaves the canvas editable while a reply is on its way, and says which edits applying would lose', async () => {
    const { reply, api } = open()
    const user = userEvent.setup()
    await ask(user, 'Tell the team')
    ;(await step(/read/)).focus()
    await user.keyboard('{Alt>}{ArrowDown}{/Alt}')
    const mine = await shownText(user)
    expect(mine.steps!.map(({ id }) => id)).toEqual(['sum', 'read'])
    reply()

    const card = await screen.findByRole('region', { name: 'Proposed change' })
    expect(card).toHaveTextContent(/You changed (read|sum) since asking/)
    await user.click(within(card).getByRole('button', { name: 'Ask again with my changes' }))
    const sent = api.calls.filter((call) => call.route === 'POST /api/assistant/messages').at(-1)?.body as { message: string; editing: { document: string } }
    expect(sent.message).toBe('Tell the team')
    expect(JSON.parse(sent.editing.document)).toEqual(mine)
  })

  it('says which skill draft to save before the workflow, and does not offer another workflow as a change to this one', async () => {
    const uses = { ...SAVED, steps: [...SAVED.steps!, { id: 'judge', type: 'skill' as const, skill: 'judge-it', input: {} }] }
    const skill = draft(undefined, { id: 11, kind: 'skill', slug: 'judge-it', name: 'Judge it', document: {}, base_version: null, latest_version: null })
    const other = draft(undefined, { id: 13, slug: 'another', name: 'Another', base_version: null, latest_version: null })
    const { reply } = open([skill, draft(uses), other])
    const user = userEvent.setup()
    await ask(user, 'Judge it, and write another workflow')
    reply()

    const card = await screen.findByRole('region', { name: 'Proposed change' })
    expect(card).toHaveTextContent('Save its new skill first: judge-it')
    expect(card).toHaveTextContent('Adds judge (judge-it)') // what the step runs, not only the id the model gave it
    expect(card).toHaveTextContent('Its note: “Tells the team at 07:00.”')
    const drafts = screen.getByRole('region', { name: 'Drafts' })
    expect(within(drafts).getByText('another')).toBeInTheDocument()
    expect(within(drafts).queryByText('brief')).not.toBeInTheDocument()
  })

  it('opens a drafted skill in the form to read and save, and then says it is saved', async () => {
    let saved = false
    const document = { slug: 'judge-it', name: 'Judge it', instructions: 'Judge.', input_schema: { type: 'object', properties: {} }, output_schema: { type: 'object', properties: {} } }
    const skill = () => draft(undefined, { id: 11, kind: 'skill', slug: 'judge-it', name: 'Judge it', note: 'Judges.', document, base_version: null, latest_version: saved ? 1 : null })
    const { reply, api } = open([], 'brief', {
      'GET /api/drafts?run_id=42': () => ({ status: 200, body: [skill()] }),
      'GET /api/skills/judge-it': () => ({ status: 404, body: { detail: { errors: ['not here'] } } }),
      'PUT /api/skills/judge-it': (body) => {
        saved = true
        return { status: 201, body: { slug: 'judge-it', name: 'Judge it', version: 1, author: 'local', created_at: '', document: body } }
      },
    })
    const user = userEvent.setup()
    await ask(user, 'Draft a judge')
    reply()

    const drafts = await screen.findByRole('region', { name: 'Skill drafts' })
    expect(drafts).toHaveTextContent('judge-it · new, not saved')
    await user.click(within(drafts).getByRole('button', { name: 'Review' }))
    const form = screen.getByRole('region', { name: 'New skill' })
    expect(form).toHaveTextContent('The assistant wrote this: read the instructions before saving')
    expect(within(form).getByLabelText('Instructions')).toHaveValue('Judge.')
    await user.click(within(form).getByRole('button', { name: 'Save skill v1' }))

    expect(await screen.findByText('Saved the skill judge-it, version 1.')).toBeInTheDocument()
    expect(api.calls.find((call) => call.route === 'PUT /api/skills/judge-it')?.body).toEqual(document)
    expect(await shownText(user)).toEqual(SAVED)
    await user.click(screen.getByRole('button', { name: 'Assistant' }))
    expect(await screen.findByText('· version 1 saved since')).toBeInTheDocument()
  })

  it('never offers a saved workflow as a change to a new one', async () => {
    const { reply } = open([draft()], null) // its draft is of `brief`, which is saved
    const user = userEvent.setup()
    await ask(user, 'Make brief run every morning')
    reply()

    expect(await screen.findByRole('region', { name: 'Drafts' })).toHaveTextContent('brief')
    expect(screen.queryByRole('region', { name: 'Proposed change' })).not.toBeInTheDocument()
  })

  it('stops showing a proposal on the canvas once another message is sent', async () => {
    const { reply } = open()
    const user = userEvent.setup()
    await ask(user, 'Tell the team')
    reply()
    await user.click(within(await screen.findByRole('region', { name: 'Proposed change' })).getByRole('button', { name: 'Preview on canvas' }))
    expect(screen.getByText('Showing the proposed change. Not applied.')).toBeInTheDocument()

    await user.type(screen.getByLabelText('Message'), 'At eight instead')
    await user.click(screen.getByRole('button', { name: 'Send' }))

    expect(screen.queryByText('Showing the proposed change. Not applied.')).not.toBeInTheDocument()
  })

  it('offers an undone change again even when it replaced an edit made meanwhile', async () => {
    const { reply } = open()
    const user = userEvent.setup()
    await ask(user, 'Tell the team')
    ;(await step(/read/)).focus()
    await user.keyboard('{Alt>}{ArrowDown}{/Alt}')
    const mine = await shownText(user)
    reply()
    await user.click(await screen.findByRole('button', { name: 'Apply anyway' }))
    expect(await shownText(user)).toEqual(PROPOSED)

    await user.click(screen.getByRole('button', { name: 'Undo' }))

    expect(await shownText(user)).toEqual(mine)
    expect(screen.getByRole('button', { name: 'Apply anyway' })).toBeInTheDocument()
  })

  it('knows after a save that a change was applied, and does not offer to put it back over later edits', async () => {
    const { reply } = open([draft()], 'brief', {
      'PUT /api/workflows/brief': (body) => ({ status: 201, body: { slug: 'brief', name: 'Brief', version: 4, author: 'local', created_at: '', document: body } }),
    })
    const user = userEvent.setup()
    await ask(user, 'Tell the team')
    reply()
    await user.click(within(await screen.findByRole('region', { name: 'Proposed change' })).getByRole('button', { name: 'Apply' }))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    // The proposal adds a schedule: saving asks first.
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Save as v4' }))
    expect(await screen.findByText('Saved as version 4.')).toBeInTheDocument()
    cleanup()

    open([draft()], 'brief', {
      'GET /api/workflows/brief': () => ({
        status: 200, body: { slug: 'brief', name: 'Brief', version: 4, author: 'local', created_at: '2026-12-10T09:00:00Z', document: PROPOSED } }),
    })
    ;(await step(/read/)).focus()
    await user.keyboard('{Alt>}{ArrowDown}{/Alt}')
    await user.click(screen.getByRole('button', { name: 'Assistant' }))

    const card = await screen.findByRole('region', { name: 'Proposed change' })
    expect(card).toHaveTextContent('Applied and saved')
    expect(within(card).queryByRole('button')).not.toBeInTheDocument()
  })

  it('starts a new workflow from a description, without asking to keep the template', async () => {
    const { reply, api } = open([draft(undefined, { slug: 'brief', base_version: null, latest_version: null })], null, {
      'GET /api/workflows/brief': () => ({ status: 404, body: { detail: { errors: ['not here'] } } }),
    })
    const user = userEvent.setup()
    await ask(user, 'Brief the team every morning')
    expect(api.calls.find((call) => call.route === 'POST /api/assistant/messages')?.body).toEqual({
      message: 'Brief the team every morning', conversation: [] })
    reply()

    await user.click(within(await screen.findByRole('region', { name: 'Proposed change' })).getByRole('button', { name: 'Apply' }))

    expect(await shownText(user)).toEqual(PROPOSED)
  })
})
