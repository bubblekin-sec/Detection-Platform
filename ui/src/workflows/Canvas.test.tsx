import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import type { DefinitionSummary, DefinitionVersion, ToolInfo } from '../api'
import { fakeApi } from '../test/fakeApi'
// A copy of the seeded definition (api/app/workflows/seed/), so the UI tests stay inside the UI project.
import seed from './fixtures/article-coverage.workflow.json?raw'
import type { WorkflowDoc } from './definitions'

afterEach(() => {
  window.history.pushState(null, '', '/')
  vi.restoreAllMocks()
})

const coverage = JSON.parse(seed) as Record<string, unknown>
const version = (number: number): DefinitionVersion => ({
  slug: 'article-coverage', name: 'Article coverage', version: number, author: 'local', created_at: '2026-12-02T14:02:00Z', document: coverage,
})

const tool = (name: string, input: ToolInfo['input_schema'], output: Record<string, unknown> = { type: 'object', properties: {} }, access: ToolInfo['access'] = 'computes'): ToolInfo => ({
  name, description: `The ${name} tool.`, for_agents: false, input_schema: input, output_schema: output, data_query_version: null,
  kind: 'code', access, assistant: false,
})
const TOOLS: ToolInfo[] = [
  tool('catalog_candidates', { properties: { techniques: { type: 'array' }, text: { type: 'string' } }, required: ['techniques'] },
    { type: 'object', properties: { candidates: { type: 'array', items: { $ref: '#/$defs/Hit' } } }, $defs: { Hit: { type: 'object', properties: { id: { type: 'string' } } } } }, 'reads_platform'),
  tool('check_techniques', { properties: { items: { type: 'array' } }, required: ['items'] },
    { type: 'object', properties: { items: { type: 'array', items: { $ref: '#/$defs/Behaviour' } } },
      $defs: { Behaviour: { type: 'object', properties: { summary: { type: 'string' }, techniques: { type: 'array' } } } } }),
  tool('get_article', { properties: { article_id: { type: 'integer' } }, required: ['article_id'] }),
  tool('lookup_technique', { properties: { technique: { type: 'string', description: 'An ATT&CK id.' } }, required: ['technique'] }),
  tool('request_review', { properties: { title: { type: 'string' } }, required: ['title'] }, undefined, 'asks_person'),
  { ...tool('list_library', { properties: {} }, undefined, 'reads_platform'), assistant: true },
]
const summary = (slug: string, tools: string[] | null = null): DefinitionSummary => ({
  slug, name: slug, description: `The ${slug} skill.`, latest_version: 1, updated_at: '2026-12-01T09:00:00Z', author: 'local',
  inputs: null, steps: null, loops: null, model_tier: 'strong', used_by: [], allowed_tools: tools, max_turns: tools ? 6 : null, max_step_tokens: null,
})
const judgeSkill = {
  slug: 'judge-coverage', name: 'Judge coverage', version: 1, author: 'local', created_at: '2026-12-01T09:00:00Z',
  document: {
    slug: 'judge-coverage',
    input_schema: { type: 'object', required: ['behaviour', 'candidates'], properties: { behaviour: { type: 'object' }, candidates: { type: 'array' } } },
    output_schema: { type: 'object', properties: { verdict: { type: 'string', enum: ['covered', 'not_covered'] } } },
  },
}

function routes(extra: Parameters<typeof fakeApi>[0] = {}) {
  return fakeApi({
    'GET /api/rules/counts': () => ({ status: 200, body: { pending_review: 0, approved: 0, rejected: 0 } }),
    'GET /api/workflows/article-coverage': () => ({ status: 200, body: version(4) }),
    'GET /api/workflows/article-coverage/versions': () => ({ status: 200, body: [{ version: 4 }] }),
    'GET /api/tools': () => ({ status: 200, body: TOOLS }),
    'GET /api/skills': () => ({ status: 200, body: [summary('judge-coverage'), summary('extract-behaviours'), summary('draft-sigma-rule'), summary('hunt', ['get_article'])] }),
    'GET /api/skills/judge-coverage': () => ({ status: 200, body: judgeSkill }),
    'GET /api/skills/extract-behaviours': () => ({ status: 404, body: { detail: { errors: ['not here'] } } }),
    'GET /api/skills/draft-sigma-rule': () => ({ status: 404, body: { detail: { errors: ['not here'] } } }),
    ...extra,
  })
}

async function openCanvas() {
  window.history.pushState(null, '', '/library/workflows/article-coverage/edit')
  render(<App />)
  return screen.findByLabelText(/Graph of Article coverage/)
}

/** Select a step the keyboard way (a pointer press starts d3-drag, which jsdom's events can't feed). */
async function selectStep(user: ReturnType<typeof userEvent.setup>, graph: HTMLElement, id: string) {
  within(graph).getByText(id, { selector: '.step-node-id' }).closest<HTMLElement>('.react-flow__node')!.focus()
  await user.keyboard('{Enter}')
}

const sentDocument = (api: ReturnType<typeof fakeApi>, route: string) =>
  api.calls.filter((call) => call.route === route).at(-1)!.body as WorkflowDoc
const ids = (steps: WorkflowDoc['steps']) => (steps ?? []).map((step) => step.id)

describe('Workflow canvas', () => {
  it('adds a step at a slot, wires it to the item, renames a step with its references and saves it all', async () => {
    const api = routes({ 'PUT /api/workflows/article-coverage': () => ({ status: 201, body: version(5) }) })
    const user = userEvent.setup()
    const graph = await openCanvas()
    expect(screen.getByRole('link', { name: 'Canvas' })).toHaveAttribute('aria-current', 'page')
    expect(await screen.findByRole('heading', { name: 'Workflow settings' })).toBeInTheDocument()

    await user.click(within(graph).getByRole('button', { name: 'Add a step inside assess, after candidates' }))
    expect(screen.getByRole('heading', { name: 'Components' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Components' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText(/^Adds inside assess, after candidates\./)).toBeInTheDocument()
    expect(screen.getByLabelText('Filter')).toHaveFocus()
    // Tools by what they touch; the approval on its own; the assistant's tools put away.
    expect(within(screen.getByRole('group', { name: 'Works on its input' })).getAllByRole('button').map((b) => b.querySelector('code')?.textContent)).toEqual(['check_techniques', 'get_article', 'lookup_technique'])
    expect(within(screen.getByRole('group', { name: 'Reads this platform' })).getAllByRole('button')).toHaveLength(1)
    expect(within(screen.getByRole('group', { name: 'Approval' })).getByRole('button')).toHaveTextContent('request_review')
    expect(screen.getByText("The library assistant's tools (1)").closest('details')).not.toHaveAttribute('open')
    expect(screen.queryByRole('group', { name: 'Loop' })).not.toBeInTheDocument() // no loop inside a loop
    await user.type(screen.getByLabelText('Filter'), 'lookup')
    await user.click(screen.getByRole('button', { name: /lookup_technique/ }))

    expect(screen.getByRole('heading', { name: 'Tool step lookup_technique' })).toHaveFocus()
    expect(screen.getByText('In assess, 2 of 3.', { exact: false })).toBeInTheDocument()
    const technique = screen.getByRole('group', { name: /^technique,/ })
    expect(technique).toHaveTextContent('Check: Not wired; it is required.')
    await user.selectOptions(within(technique).getByLabelText('Source'), 'item')
    const field = within(screen.getByRole('group', { name: /^technique,/ })).getByLabelText('Field')
    expect(within(field).getByRole('option', { name: 'techniques · array (expects string)' })).toBeInTheDocument()
    await user.selectOptions(field, 'techniques')
    expect(within(screen.getByRole('group', { name: /^technique,/ })).getByText('"$item.techniques"')).toBeInTheDocument()

    await selectStep(user, graph, 'candidates')
    const id = await screen.findByLabelText('Id')
    await user.clear(id)
    await user.type(id, 'catalog_hits{Enter}')
    // report reads assess's output, whose items name their outputs by sub-step id: no reference can follow the rename.
    expect(screen.getByRole('status')).toHaveTextContent(
      "Renamed candidates to catalog_hits; 1 reference updated. report reads assess's output, where each item's outputs are named by step id: check it doesn't expect candidates.")

    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText(/^Saved as version/)).toBeInTheDocument()
    expect(window.location.pathname).toBe('/library/workflows/article-coverage/edit') // saving stays on the canvas
    const saved = sentDocument(api, 'PUT /api/workflows/article-coverage')
    const loop = saved.steps!.find((step) => step.id === 'assess')!
    expect(ids(loop.steps)).toEqual(['catalog_hits', 'lookup_technique', 'judge'])
    expect(loop.steps![1]).toEqual({ id: 'lookup_technique', type: 'tool', tool: 'lookup_technique', input: { technique: '$item.techniques' } })
    expect(loop.steps![2].input!.candidates).toBe('$steps.catalog_hits.output.candidates')
  })

  it('marks a step moved above its source at once, shows the API’s problem on it, and undoes the move', async () => {
    routes({
      'PUT /api/workflows/article-coverage': () => ({
        status: 422, body: { detail: { errors: ["steps.4.steps.0.input.candidates: no step 'candidates' before this one"] } },
      }),
    })
    const user = userEvent.setup()
    const graph = await openCanvas()

    await selectStep(user, graph, 'judge')
    await user.click(await screen.findByRole('button', { name: 'Move up' }))
    expect(screen.getByText('Moved judge inside assess, first.')).toBeInTheDocument()
    expect(screen.getByText('In assess, 1 of 2.', { exact: false })).toBeInTheDocument()
    const candidates = screen.getByRole('group', { name: /^candidates,/ })
    expect(within(candidates).getByText("Reads candidates, which doesn't run before it here.", { exact: false })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('heading', { name: '1 problem. Nothing was saved.' })).toBeInTheDocument()
    expect(within(screen.getByRole('group', { name: /^candidates,/ })).getByText(/no step 'candidates' before this one/)).toBeInTheDocument()
    const judgeNode = within(graph).getByText('judge').closest('.step-node')!
    expect(judgeNode).toHaveTextContent('1 problem')

    await user.click(screen.getByRole('button', { name: 'Undo' }))
    expect(screen.getByText('In assess, 2 of 2.', { exact: false })).toBeInTheDocument()
    expect(within(graph).getByText('judge').closest('.step-node')).toHaveTextContent('1 problem') // it follows the step
    expect(screen.getByText('assess › judge › input.candidates')).toBeInTheDocument()

    await user.click(screen.getByRole('link', { name: 'JSON' }))
    const text = screen.getByLabelText('Definition (JSON)') as HTMLTextAreaElement
    const loop = (JSON.parse(text.value) as WorkflowDoc).steps!.find((step) => step.id === 'assess')!
    expect(ids(loop.steps)).toEqual(['candidates', 'judge'])
    expect(window.location.search).toBe('?view=json')
  })

  it('deletes a step, names what still reads it, and checks without saving', async () => {
    const api = routes({
      'POST /api/workflows/article-coverage/validate': () => ({
        status: 422, body: { detail: { errors: ["steps.4.steps.0.input.candidates: no step 'candidates' before this one"] } },
      }),
    })
    const user = userEvent.setup()
    const graph = await openCanvas()

    await selectStep(user, graph, 'candidates')
    await user.click(await screen.findByRole('button', { name: 'Delete' }))
    expect(screen.getByText('Deleted candidates. judge still reads it.')).toBeInTheDocument()
    expect(within(graph).queryByText('candidates')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Check' }))
    expect(await screen.findByRole('heading', { name: '1 problem. Nothing was saved.' })).toBeInTheDocument()
    expect(ids(sentDocument(api, 'POST /api/workflows/article-coverage/validate').steps![4].steps)).toEqual(['judge'])
    expect(api.calls.some((call) => call.route.startsWith('PUT'))).toBe(false)

    await user.click(screen.getByRole('link', { name: 'JSON' }))
    await user.click(screen.getByRole('button', { name: 'Show judge' }))
    expect(screen.getByRole('link', { name: 'Canvas' })).toHaveAttribute('aria-current', 'page')
    expect(await screen.findByRole('heading', { name: 'Skill step judge' })).toHaveFocus()
    expect(screen.getByRole('group', { name: /^candidates,/ })).toHaveTextContent("Problem: no step 'candidates' before this one")
  })

  it('keeps the edit across views and sends an unparseable document back to the JSON view at its line', async () => {
    routes()
    const user = userEvent.setup()
    window.history.pushState(null, '', '/library/workflows/article-coverage/edit?view=json')
    render(<App />)

    const text = (await screen.findByLabelText('Definition (JSON)')) as HTMLTextAreaElement
    fireEvent.change(text, { target: { value: `${text.value}x` } })
    await user.click(screen.getByRole('link', { name: 'Canvas' }))

    expect(screen.getByText(/The JSON doesn't parse \(line \d+\)/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /^Go to line \d+$/ }))
    const again = screen.getByLabelText('Definition (JSON)') as HTMLTextAreaElement
    expect(again).toHaveFocus()
    expect(again.value.endsWith('}x')).toBe(true) // the same unsaved edit
    expect(again.value.slice(again.selectionStart, again.selectionEnd)).toBe('}x')
  })

  it('moves a step with Alt+Up on the canvas and to any place with Move to', async () => {
    routes()
    const user = userEvent.setup()
    const graph = await openCanvas()

    within(graph).getByText('report', { selector: '.step-node-id' }).closest<HTMLElement>('.react-flow__node')!.focus()
    await user.keyboard('{Alt>}{ArrowUp}{/Alt}')
    expect(screen.getByText('Moved report inside assess, after judge.')).toBeInTheDocument()
    expect(globalThis.document.activeElement?.getAttribute('data-id')).toBe('report') // still on the step, to press again
    await user.keyboard('{Alt>}{ArrowUp}{/Alt}')
    expect(screen.getByText('Moved report inside assess, after candidates.')).toBeInTheDocument()
    await user.keyboard('{Alt>}{ArrowDown}{/Alt}')

    await selectStep(user, graph, 'report')
    await user.selectOptions(await screen.findByLabelText('Move to'), 'after drafts')
    expect(screen.getByText('Moved report after drafts.')).toBeInTheDocument()
    expect(screen.getByText('Step 7 of 7.', { exact: false })).toBeInTheDocument()

    await user.click(screen.getByRole('link', { name: 'JSON' }))
    const document = JSON.parse((screen.getByLabelText('Definition (JSON)') as HTMLTextAreaElement).value) as WorkflowDoc
    expect(ids(document.steps)).toEqual(['article', 'extract', 'quotes', 'techniques', 'assess', 'drafts', 'report'])
  })

  it('undoes and redoes from the keyboard, and typing in the JSON ends the canvas history', async () => {
    routes()
    const user = userEvent.setup()
    const graph = await openCanvas()

    await selectStep(user, graph, 'report')
    await user.click(await screen.findByRole('button', { name: 'Move up' }))
    expect(screen.getByText('In assess, 3 of 3.', { exact: false })).toBeInTheDocument()
    screen.getByRole('button', { name: 'Undo' }).focus()
    await user.keyboard('{Control>}z{/Control}')
    expect(screen.getByText('Step 6 of 7.', { exact: false })).toBeInTheDocument()
    await user.keyboard('{Control>}{Shift>}z{/Shift}{/Control}')
    expect(screen.getByText('In assess, 3 of 3.', { exact: false })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Undo' })).toBeEnabled()

    await user.click(screen.getByRole('link', { name: 'JSON' }))
    await user.type(screen.getByLabelText('Definition (JSON)'), ' ')
    await user.click(screen.getByRole('link', { name: 'Canvas' }))
    expect(await screen.findByRole('button', { name: 'Undo' })).toBeDisabled()
  })

  it('sends a document whose steps are not a list to the JSON view, keeping the edit', async () => {
    routes({
      'PUT /api/workflows/article-coverage': () => ({ status: 422, body: { detail: { errors: ['steps.4.steps.1.input.candidates: wrong'] } } }),
    })
    const user = userEvent.setup()
    window.history.pushState(null, '', '/library/workflows/article-coverage/edit?view=json')
    render(<App />)
    const text = (await screen.findByLabelText('Definition (JSON)')) as HTMLTextAreaElement
    fireEvent.change(text, { target: { value: `${text.value} ` } })
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('heading', { name: '1 problem. Nothing was saved.' })).toBeInTheDocument()

    const broken = JSON.stringify({ ...coverage, steps: {} })
    fireEvent.change(text, { target: { value: broken } }) // problems keyed to steps, and no steps to find them in
    expect(screen.getByText('judge (removed) › input.candidates')).toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: 'Canvas' }))
    expect(screen.getByText(/The canvas needs a JSON object whose steps, inputs and sub-steps are lists of objects/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Open the JSON view' }))
    expect(screen.getByLabelText('Definition (JSON)')).toHaveValue(broken)
  })

  it('says a problem’s step was removed instead of pinning it on the step now in its place', async () => {
    routes({
      'POST /api/workflows/article-coverage/validate': () => ({
        status: 422, body: { detail: { errors: ['steps.4.steps.0.input.techniques: wrong'] } },
      }),
    })
    const user = userEvent.setup()
    const graph = await openCanvas()
    await user.click(screen.getByRole('button', { name: 'Check' }))
    const problem = (await screen.findByText('assess › candidates › input.techniques')).closest('li')!
    expect(within(problem).getByRole('button', { name: /^Line \d+$/ })).toBeInTheDocument()

    await selectStep(user, graph, 'candidates')
    await user.click(await screen.findByRole('button', { name: 'Delete' }))
    expect(screen.getByRole('heading', { name: 'Workflow settings' })).toHaveFocus()
    const gone = screen.getByText('candidates (removed) › input.techniques').closest('li')!
    expect(within(gone).queryByRole('button')).not.toBeInTheDocument()
  })

  it('checks without problems and refuses an input name that is taken or malformed', async () => {
    const api = routes({ 'POST /api/workflows/article-coverage/validate': () => ({ status: 200, body: { errors: [] } }) })
    const user = userEvent.setup()
    await openCanvas()
    await user.click(await screen.findByRole('button', { name: 'Check' }))
    expect(await screen.findByText('Checked: no problems. Nothing was saved.')).toBeInTheDocument()
    expect(api.calls.some((call) => call.route.startsWith('PUT'))).toBe(false)

    const input = screen.getByRole('group', { name: 'article_id' })
    const name = within(input).getByLabelText('Name')
    await user.clear(name)
    await user.type(name, 'Bad Name{Enter}')
    expect(within(input).getByText('Use a-z, 0-9 and _, starting with a letter.')).toBeInTheDocument()
    await user.clear(name)
    await user.type(name, 'id{Enter}')
    expect(screen.getByText('Renamed the input article_id to id; references updated.')).toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: 'JSON' }))
    const document = JSON.parse((screen.getByLabelText('Definition (JSON)') as HTMLTextAreaElement).value) as WorkflowDoc
    expect(document.steps![0].input).toEqual({ article_id: '$input.id' })
  })

  it('sets the trigger to new articles or a schedule with times and days, in the same document', async () => {
    routes()
    const user = userEvent.setup()
    await openCanvas()
    const trigger = await screen.findByRole('group', { name: 'Trigger' })
    await user.click(within(trigger).getByRole('radio', { name: /each new article/ }))
    expect(screen.getByText('Runs for each new article that passes the priority gate.')).toBeInTheDocument()
    expect(within(trigger).getByLabelText('Article id goes to')).toHaveValue('article_id')

    await user.click(within(trigger).getByRole('radio', { name: 'On a schedule' }))
    expect(screen.getByText('Runs every day at 06:00 UTC.')).toBeInTheDocument()
    const time = within(trigger).getByLabelText('Times (UTC)')
    await user.clear(time)
    await user.type(time, '7am{Enter}')
    expect(within(trigger).getByText("7am isn't a time as HH:MM, 24-hour, UTC.")).toBeInTheDocument()
    await user.clear(time)
    await user.type(time, '17:00, 07:30{Enter}')
    expect(screen.getByText('Runs every day at 07:30 and 17:00 UTC.')).toBeInTheDocument()
    const days = within(trigger).getByRole('group', { name: 'Days (UTC)' })
    await user.click(within(days).getByRole('button', { name: 'Weekdays' }))
    expect(screen.getByText('Runs on weekdays at 07:30 and 17:00 UTC.')).toBeInTheDocument()
    await user.click(within(days).getByRole('checkbox', { name: 'Tue' }))
    await user.click(within(days).getByRole('checkbox', { name: 'Thu' }))
    expect(screen.getByText('Runs on Mon, Wed and Fri at 07:30 and 17:00 UTC.')).toBeInTheDocument()
    await user.click(within(days).getByRole('checkbox', { name: 'Mon' }))
    await user.click(within(days).getByRole('checkbox', { name: 'Wed' }))
    await user.click(within(days).getByRole('checkbox', { name: 'Fri' })) // the last one stays, and says why
    expect(within(days).getByRole('alert')).toHaveTextContent('A schedule runs on at least one day.')
    expect(within(days).getByRole('checkbox', { name: 'Fri' })).toBeChecked()
    await user.click(within(days).getByRole('checkbox', { name: 'Mon' }))
    await user.click(within(days).getByRole('checkbox', { name: 'Wed' }))
    expect(within(days).queryByRole('alert')).not.toBeInTheDocument()
    const fixed = within(trigger).getByLabelText('Run input (JSON)')
    await user.clear(fixed)
    await user.type(fixed, '{{"article_id": 12}')
    await user.tab()
    await user.click(screen.getByRole('link', { name: 'JSON' }))
    const document = JSON.parse((screen.getByLabelText('Definition (JSON)') as HTMLTextAreaElement).value) as WorkflowDoc
    expect(document.trigger).toEqual({
      type: 'schedule', daily_at: ['07:30', '17:00'], days: ['mon', 'wed', 'fri'], input: { article_id: 12 },
    })
  })

  it('selects the trigger, adds from Components where the selection is, and says what a tool and an agent touch', async () => {
    routes({
      'GET /api/skills/hunt': () => ({ status: 200, body: { slug: 'hunt', name: 'Hunt', version: 1, author: 'local', created_at: '2026-12-01T09:00:00Z',
        document: { slug: 'hunt', instructions: 'Read the article, then decide.', allowed_tools: ['get_article', 'gone_tool'],
          limits: { max_turns: 6, max_step_tokens: 120000 }, input_schema: { type: 'object', properties: {} }, output_schema: { type: 'object', properties: {} } } } }),
    })
    const user = userEvent.setup()
    const graph = await openCanvas()

    // The trigger is a node: choosing it shows its settings.
    const trigger = graph.querySelector<HTMLElement>('.react-flow__node[data-id="$trigger"]')!
    expect(trigger).toHaveTextContent('TriggerManualSomeone starts it')
    trigger.focus()
    await user.keyboard('{Enter}')
    expect(await screen.findByRole('heading', { name: 'Trigger' })).toHaveFocus()
    expect(graph.querySelectorAll('.step-edge.is-dimmed')).toHaveLength(0) // no edge meets it: nothing fades

    await user.click(screen.getByRole('button', { name: 'Components' }))
    expect(screen.getByText(/^Adds before article\./)).toBeInTheDocument() // the trigger: first
    await selectStep(user, graph, 'article')
    expect(screen.getByText(/^Adds after article\./)).toBeInTheDocument()
    await user.click(within(graph).getByRole('button', { name: 'Add a step after extract' }))
    expect(screen.getByText(/^Adds after extract\./)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Use the selected step' }))
    expect(screen.getByText(/^Adds after article\./)).toBeInTheDocument()
    expect(screen.getByLabelText('Filter')).toHaveFocus()

    await user.type(screen.getByLabelText('Filter'), 'library')
    expect(screen.getByText("The library assistant's tools (1)").closest('details')).toHaveAttribute('open') // a filter that matches opens it
    await user.clear(screen.getByLabelText('Filter'))

    await user.click(within(screen.getByRole('group', { name: 'Reads this platform' })).getByRole('button', { name: /catalog_candidates/ }))
    expect(screen.getByRole('heading', { name: 'Tool step catalog_candidates' })).toHaveFocus()
    expect(screen.getByRole('button', { name: 'Details' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText(/^Reads this platform\. Reads this platform's articles/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'About this tool' })).toHaveAttribute('href', '/library/tools/catalog_candidates')

    await user.click(screen.getByRole('button', { name: 'Components' }))
    await user.click(within(screen.getByRole('group', { name: 'Agents' })).getByRole('button', { name: /hunt/ }))
    expect(await screen.findByText('Tools it may call (2)')).toBeInTheDocument()
    const tools = screen.getByText('Tools it may call (2)').closest('div')!
    expect(within(tools).getByRole('link', { name: 'get_article' })).toHaveAttribute('href', '/library/tools/get_article')
    expect(tools).toHaveTextContent('get_article · Works on its input')
    expect(tools).toHaveTextContent('gone_tool Not a tool here: saving the skill is refused.')
    expect(tools).toHaveTextContent('Up to 6 turns and 120,000 tokens.')
    expect(screen.getByText('Instructions · 5 words')).toBeInTheDocument()

    // Unselecting the trigger leaves focus alone, as for any step.
    await user.click(screen.getByRole('button', { name: 'Details' }))
    graph.querySelector<HTMLElement>('.react-flow__node[data-id="$trigger"]')!.focus()
    await user.keyboard('{Enter}')
    expect(await screen.findByRole('heading', { name: 'Trigger' })).toHaveFocus()
    graph.querySelector<HTMLElement>('.react-flow__node[data-id="$trigger"]')!.focus()
    await user.keyboard('{Escape}')
    expect(screen.getByRole('heading', { name: 'Workflow settings' })).not.toHaveFocus()
  })

  it('keeps quoted condition values as text when more are added to an untyped field', async () => {
    routes()
    const user = userEvent.setup()
    const graph = await openCanvas()
    await selectStep(user, graph, 'write')
    const values = await screen.findByLabelText('Values (comma-separated)')
    expect(values).toHaveValue('true')
    await user.clear(values)
    await user.type(values, '"true", "5"{Enter}')
    expect(screen.getByText('["true","5"]')).toBeInTheDocument()
    expect(screen.getByLabelText('Values (comma-separated)')).toHaveValue('"true", "5"')
    await user.type(screen.getByLabelText('Values (comma-separated)'), ', 7{Enter}')
    expect(screen.getByText('["true","5",7]')).toBeInTheDocument()
  })

  it('forgets a chosen + that the document no longer has', async () => {
    routes()
    const user = userEvent.setup()
    const graph = await openCanvas()
    await user.click(within(graph).getByRole('button', { name: 'Add a step inside assess, first' }))
    expect(screen.getByText(/^Adds inside assess, first\./)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Details' }))
    await selectStep(user, graph, 'assess')
    await user.click(await screen.findByRole('button', { name: 'Delete' }))
    await user.click(screen.getByRole('button', { name: 'Components' }))
    expect(screen.getByText(/^Adds after drafts\./)).toBeInTheDocument() // nothing selected: at the end
    expect(screen.queryByRole('button', { name: 'Use the selected step' })).not.toBeInTheDocument()
  })
})
