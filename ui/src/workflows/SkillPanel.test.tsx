import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { fakeApi } from '../test/fakeApi'
import { DefinitionEditor, type EditorView } from './DefinitionEditor'
import type { SkillDoc, WorkflowDoc } from './definitions'

afterEach(() => {
  sessionStorage.clear()
  vi.restoreAllMocks()
})

const HIT = { type: 'object', required: ['id'], properties: { id: { type: 'string' }, note: { anyOf: [{ type: 'string' }, { type: 'null' }], default: null } } }
const TOOLS = [
  { name: 'get_article', description: 'Reads one article.', for_agents: true, data_query_version: null,
    input_schema: { type: 'object', properties: { article_id: { type: 'integer' } }, required: ['article_id'] },
    output_schema: { type: 'object', required: ['title', 'hits'], properties: { title: { type: 'string' }, hits: { type: 'array', items: { $ref: '#/$defs/Hit' } } }, $defs: { Hit: HIT } } },
]
const SAVED: WorkflowDoc = {
  slug: 'brief', name: 'Brief', description: '', trigger: { type: 'manual' }, inputs: [{ name: 'article_id', type: 'integer', required: true, description: '' }],
  limits: { token_budget: 1000 },
  steps: [
    { id: 'article', type: 'tool', tool: 'get_article', input: { article_id: '$input.article_id' } },
    { id: 'sum', type: 'skill', skill: 'sum-up', input: { title: '$steps.article.output.title' } },
  ],
}
const SUM_UP: SkillDoc = {
  slug: 'sum-up', name: 'Sum up', description: 'Sums up.', instructions: 'Sum up.', model_tier: 'fast', limits: { max_output_tokens: 500 }, allowed_tools: [],
  input_schema: { type: 'object', required: ['title'], properties: { title: { type: 'string', maxLength: 90 } } },
  output_schema: { type: 'object', required: ['text'], properties: { text: { type: 'string' } } },
}
const summary = { slug: 'sum-up', name: 'Sum up', description: 'Sums up.', latest_version: 2, updated_at: '2026-12-01T09:00:00Z', author: 'local',
  inputs: null, steps: null, loops: null, model_tier: 'fast', used_by: ['brief', 'daily'], allowed_tools: [], max_turns: null, max_step_tokens: null }
const version = (slug: string, number: number, document: unknown) => ({ slug, name: slug, version: number, author: 'local', created_at: '2026-12-10T09:00:00Z', document })

function open(extra: Parameters<typeof fakeApi>[0] = {}) {
  const api = fakeApi({
    'GET /api/workflows/brief': () => ({ status: 200, body: version('brief', 3, SAVED) }),
    'GET /api/workflows/brief/versions': () => ({ status: 200, body: [{ version: 3, author: 'local', created_at: '2026-12-10T09:00:00Z' }] }),
    'GET /api/tools': () => ({ status: 200, body: TOOLS }),
    'GET /api/skills': () => ({ status: 200, body: [summary] }),
    'GET /api/skills/sum-up': () => ({ status: 200, body: version('sum-up', 2, SUM_UP) }),
    'GET /api/skills/pick-hits': () => ({ status: 404, body: { detail: { errors: ['not here'] } } }),
    'PUT /api/skills/pick-hits': (body) => ({ status: 201, body: version('pick-hits', 1, body) }),
    'PUT /api/skills/sum-up': (body) => ({ status: 201, body: version('sum-up', 3, body) }),
    ...extra,
  })
  function Page() {
    const [view, setView] = useState<EditorView>('canvas')
    return <DefinitionEditor kind="workflow" slug="brief" from={null} view={view} onViewChange={setView} onSaved={() => {}} onCancel={() => {}} />
  }
  render(<Page />)
  return api
}

async function shownText(user: ReturnType<typeof userEvent.setup>): Promise<WorkflowDoc> {
  await user.click(screen.getByRole('link', { name: 'JSON' }))
  const text = (screen.getByLabelText('Definition (JSON)') as HTMLTextAreaElement).value
  await user.click(screen.getByRole('link', { name: 'Canvas' }))
  return JSON.parse(text) as WorkflowDoc
}
const sent = (api: ReturnType<typeof fakeApi>, route: string) => api.calls.find((call) => call.route === route)?.body as SkillDoc

describe('A skill beside the canvas', () => {
  it('is written as a form, takes an earlier step\'s output whole, and is added as a wired step', async () => {
    const api = open()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Add a step after article' }))
    await user.type(screen.getByLabelText('Filter'), 'Pick hits')
    await user.click(screen.getByRole('button', { name: /^New skill “Pick hits”/ }))

    expect(screen.getByLabelText('Name')).toHaveValue('Pick hits')
    expect(screen.getByLabelText('Slug')).toHaveValue('pick-hits')
    await user.type(screen.getByLabelText('Instructions'), 'Pick the hits that matter.')
    await user.selectOptions(screen.getByLabelText('Add from an earlier step'), 'article › hits (array)')
    const input = screen.getByRole('group', { name: 'Fields of the input' })
    expect(within(input).getByRole('group', { name: 'Field hits' })).toBeInTheDocument()
    expect(within(input).getByRole('group', { name: 'Fields of each entry of hits' })).toBeInTheDocument()
    const output = screen.getByRole('group', { name: 'Fields of the output' })
    await user.click(within(output).getByRole('button', { name: 'Add a field' }))
    const name = within(output).getByLabelText('Name')
    await user.clear(name)
    await user.type(name, 'reason{Enter}')
    await user.click(screen.getByRole('button', { name: 'Save skill v1 and add its step' }))

    expect(await screen.findByText('Saved the skill pick-hits, version 1, and added pick_hits.')).toBeInTheDocument()
    const skill = sent(api, 'PUT /api/skills/pick-hits')
    expect(skill.instructions).toBe('Pick the hits that matter.')
    expect(skill.input_schema).toEqual({
      type: 'object', required: ['hits'],
      properties: { hits: { type: 'array', items: { type: 'object', required: ['id'], properties: { id: { type: 'string' }, note: { type: 'string' } } } } },
    })
    expect(skill.output_schema).toEqual({ type: 'object', required: ['reason'], properties: { reason: { type: 'string' } } })
    expect((await shownText(user)).steps![1]).toEqual({ id: 'pick_hits', type: 'skill', skill: 'pick-hits', input: { hits: '$steps.article.output.hits' } })
    expect(api.calls.some((call) => call.route.startsWith('PUT /api/workflows'))).toBe(false)
    await user.click(screen.getByRole('button', { name: 'Undo' }))
    expect(await shownText(user)).toEqual(SAVED)
  })

  it('keeps a field\'s wiring when it is renamed, and puts a refused save\'s problems by their fields', async () => {
    let refuse = true
    open({
      'PUT /api/skills/pick-hits': (body) =>
        refuse
          ? { status: 422, body: { detail: { errors: ['instructions: String should have at least 1 character', 'input_schema.properties.heading.type: bad'] } } }
          : { status: 201, body: version('pick-hits', 1, body) },
    })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Add a step after article' }))
    await user.click(screen.getByRole('button', { name: /^New skill/ }))
    await user.type(screen.getByLabelText('Name'), 'Pick hits')
    await user.selectOptions(screen.getByLabelText('Add from an earlier step'), 'article › title (string)')
    const name = within(screen.getByRole('group', { name: 'Field title' })).getByLabelText('Name')
    await user.clear(name)
    await user.type(name, 'heading{Enter}')
    const save = () => user.click(screen.getByRole('button', { name: 'Save skill v1 and add its step' }))
    await save()

    expect(await screen.findByText("2 problems. The skill wasn't saved.")).toHaveFocus()
    expect(screen.getByText(/String should have at least 1 character/)).toBeInTheDocument()
    expect(screen.getByText('Problem: heading.type: bad')).toBeInTheDocument()

    refuse = false
    await save()
    expect(await screen.findByText(/and added pick_hits/)).toBeInTheDocument()
    expect((await shownText(user)).steps![1].input).toEqual({ heading: '$steps.article.output.title' })
  })

  it('changes a saved skill from its step, says who else runs it, and moves the step with its tools', async () => {
    const api = open()
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    const user = userEvent.setup()
    ;(await screen.findByRole('group', { name: /sum/ })).focus()
    await user.keyboard('{Enter}')
    await user.click(await screen.findByRole('button', { name: 'Edit skill' }))

    const panel = await screen.findByRole('region', { name: 'Skill sum-up' })
    expect(panel).toHaveTextContent('Saving makes version 3 of the skill at once: daily runs it too, from its next run.')
    expect(within(panel).queryByLabelText('Slug')).not.toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Save skill v3' })).toBeDisabled()
    await user.click(within(panel).getByRole('checkbox', { name: 'get_article' }))
    expect(within(panel).getByLabelText('Most turns')).toHaveValue(8)

    // Another step can be looked at meanwhile; the skill isn't lost, and leaving it asks.
    ;(await screen.findByRole('group', { name: /^Step 1/ })).focus()
    await user.keyboard('{Enter}')
    expect(screen.queryByRole('region', { name: 'Skill sum-up' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Continue editing it' }))
    await user.click(within(screen.getByRole('region', { name: 'Skill sum-up' })).getByRole('button', { name: 'Cancel' }))
    expect(confirm).toHaveBeenCalledWith('Discard your unsaved skill sum-up?')

    await user.click(screen.getByRole('button', { name: 'Save skill v3' }))

    expect(await screen.findByText('Saved the skill sum-up, version 3.')).toBeInTheDocument()
    expect(sent(api, 'PUT /api/skills/sum-up')).toEqual({
      ...SUM_UP, allowed_tools: ['get_article'], limits: { max_output_tokens: 500, max_turns: 8, max_step_tokens: 100000 },
    })
    expect((await shownText(user)).steps![1]).toEqual({ ...SAVED.steps![1], type: 'agent' })
  })
})

describe('A skill on its own page', () => {
  it('opens as a form over the same document as the JSON, keeping what the form has no control for', async () => {
    fakeApi({
      'GET /api/skills/sum-up': () => ({ status: 200, body: version('sum-up', 2, SUM_UP) }),
      'GET /api/skills/sum-up/versions': () => ({ status: 200, body: [{ version: 2, author: 'local', created_at: '2026-12-10T09:00:00Z' }] }),
      'GET /api/tools': () => ({ status: 200, body: TOOLS }),
    })
    const user = userEvent.setup()
    function Page() {
      const [view, setView] = useState<EditorView>('canvas')
      return <DefinitionEditor kind="skill" slug="sum-up" from={null} view={view} onViewChange={setView} onSaved={() => {}} onCancel={() => {}} />
    }
    render(<Page />)

    await user.type(await screen.findByLabelText('Instructions'), ' Be brief.')
    await user.selectOptions(screen.getByLabelText('Model'), 'strong')
    await user.click(within(screen.getByRole('group', { name: 'Field title' })).getByRole('checkbox', { name: 'Required' }))
    expect(screen.getByText(/^Changes from version 2:/)).toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: 'JSON' }))

    expect(screen.getByLabelText('Instructions')).toHaveValue('Sum up. Be brief.')
    const { instructions: _instructions, ...rest } = SUM_UP
    expect(JSON.parse((screen.getByLabelText('Everything else (JSON)') as HTMLTextAreaElement).value)).toEqual({
      ...rest, model_tier: 'strong', input_schema: { ...SUM_UP.input_schema, required: [] },
    })
  })
})
