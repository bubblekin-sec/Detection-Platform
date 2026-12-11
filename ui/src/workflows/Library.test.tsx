import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import type { DefinitionSummary, DefinitionVersion, ToolInfo, WorkflowRun } from '../api'
import { fakeApi } from '../test/fakeApi'
// A copy of the seeded definition (api/app/workflows/seed/), so the UI tests stay inside the UI project.
import seed from './fixtures/article-coverage.workflow.json?raw'

afterEach(() => {
  window.history.pushState(null, '', '/')
  vi.restoreAllMocks()
})

const coverage = JSON.parse(seed) as Record<string, unknown>
const counts = { pending_review: 0, approved: 0, rejected: 0 }

const workflowSummary: DefinitionSummary = {
  slug: 'article-coverage', name: 'Article coverage', description: 'Checks coverage and drafts rules for gaps.',
  latest_version: 4, updated_at: '2026-12-02T14:02:00Z', author: 'local',
  inputs: [{ name: 'article_id', type: 'integer' }], steps: 7, loops: 2, model_tier: null, used_by: null,
  allowed_tools: null, max_turns: null, max_step_tokens: null,
}
const skill = (slug: string, tier: 'fast' | 'strong', usedBy: string[]): DefinitionSummary => ({
  slug, name: slug.replace('-', ' '), description: `The ${slug} skill.`, latest_version: 2, updated_at: '2026-12-01T09:00:00Z',
  author: 'local', inputs: null, steps: null, loops: null, model_tier: tier, used_by: usedBy,
  allowed_tools: null, max_turns: null, max_step_tokens: null,
})
const skills = [skill('draft-sigma-rule', 'strong', ['article-coverage']), skill('judge-coverage', 'strong', ['article-coverage']), skill('unused-skill', 'fast', [])]

const version = (number: number, document = coverage): DefinitionVersion => ({
  slug: 'article-coverage', name: 'Article coverage', version: number, author: 'local', created_at: '2026-12-02T14:02:00Z', document,
})
const versions = [4, 3, 2, 1].map((number) => ({ version: number, author: 'local', created_at: '2026-12-02T14:02:00Z' }))

function routes(extra: Parameters<typeof fakeApi>[0] = {}) {
  return fakeApi({
    'GET /api/rules/counts': () => ({ status: 200, body: counts }),
    'GET /api/workflows': () => ({ status: 200, body: [workflowSummary] }),
    'GET /api/skills': () => ({ status: 200, body: skills }),
    'GET /api/data-queries': () => ({ status: 200, body: [] }),
    'GET /api/hunting-queries': () => ({ status: 200, body: [] }),
    'GET /api/tools': () => ({ status: 200, body: [] }),
    'GET /api/workflows/article-coverage': () => ({ status: 200, body: version(4) }),
    'GET /api/workflows/article-coverage/versions': () => ({ status: 200, body: versions }),
    'GET /api/workflows/article-coverage/versions/1': () => ({ status: 200, body: version(1) }),
    ...extra,
  })
}

function open(path: string) {
  window.history.pushState(null, '', path)
  return render(<App />)
}

describe('Library list', () => {
  it('lists workflows and skills, filters in the URL and opens an entry', async () => {
    routes()
    const user = userEvent.setup()
    open('/library')

    expect(await screen.findByRole('heading', { name: 'Workflows (1)' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Library' })).toHaveAttribute('aria-current', 'page')
    const row = screen.getByRole('link', { name: 'Article coverage' }).closest('tr')!
    expect(row).toHaveTextContent('article_id: integer')
    expect(row).toHaveTextContent('7 · 2 loops')
    expect(row).toHaveTextContent('v4')
    const unused = screen.getByRole('link', { name: 'unused skill' }).closest('tr')!
    expect(unused).toHaveTextContent('fast model')
    expect(unused).toHaveTextContent('None')

    await user.type(screen.getByLabelText('Filter'), 'judge')
    expect(window.location.search).toBe('?q=judge')
    expect(screen.queryByRole('heading', { name: /Workflows/ })).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Skills (1)' })).toBeInTheDocument()

    await user.clear(screen.getByLabelText('Filter'))
    await user.click(screen.getByRole('link', { name: 'Article coverage' }))
    expect(window.location.pathname).toBe('/library/workflows/article-coverage')
    expect(await screen.findByRole('heading', { name: 'Article coverage', level: 1 })).toBeInTheDocument()
  })

  it('says how to add the built-in definitions to an empty library', async () => {
    routes({ 'GET /api/workflows': () => ({ status: 200, body: [] }), 'GET /api/skills': () => ({ status: 200, body: [] }) })
    open('/library')

    expect(await screen.findByText(/seed-workflows/)).toBeInTheDocument()
  })
})

describe('Workflow page', () => {
  it('shows the graph and the selected step’s wiring', async () => {
    routes()
    const user = userEvent.setup()
    open('/library/workflows/article-coverage')

    expect(await screen.findByText(/v4 \(latest\)/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Graph' })).toHaveAttribute('aria-current', 'page')
    const graph = await screen.findByLabelText(/Graph of Article coverage/)
    expect(within(graph).getByText('judge')).toBeInTheDocument()
    expect(within(graph).getAllByText('Only when existing.output.needed is true')).toHaveLength(3) // write, check, save
    expect(within(graph).getByText('judge-coverage v2 · strong model')).toBeInTheDocument()

    await user.click(within(graph).getByText('judge'))
    const panel = await screen.findByRole('complementary', { name: 'Step judge' })
    expect(within(panel).getByText('item')).toBeInTheDocument() // behaviour <- $item, as a chip
    await user.click(within(panel).getByRole('button', { name: 'candidates.output.candidates' }))
    expect(screen.getByRole('complementary', { name: 'Step candidates' })).toHaveFocus() // not lost with the button

    const node = within(graph).getByText('report').closest<HTMLElement>('.react-flow__node')!
    node.focus()
    await user.keyboard('{Enter}')
    expect(screen.getByRole('complementary', { name: 'Step report' })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    expect(screen.getByRole('complementary', { name: 'Workflow details' })).toBeInTheDocument()
  })

  it('names the steps when a version no longer fits its skills, and runs the version on screen', async () => {
    const api = routes({
      'POST /api/workflows/article-coverage/runs': () => ({
        status: 409,
        body: {
          detail: {
            errors: [
              "Version 4 of 'article-coverage' no longer fits the current skills or tools; save a corrected version to run it.",
              'steps.4.steps.1.input.candidates: is not an input of skill judge-coverage',
            ],
          },
        },
      }),
    })
    const user = userEvent.setup()
    open('/library/workflows/article-coverage')

    await user.click(await screen.findByRole('button', { name: 'Run' }))
    await user.type(screen.getByLabelText('article_id'), '12')
    await user.click(screen.getByRole('button', { name: 'Queue run' }))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('assess › judge › input.candidates: is not an input of skill judge-coverage')
    expect(within(alert).getByRole('button', { name: 'Open in editor' })).toBeInTheDocument()
    // "Run" on the latest version queues that version, not whatever is latest by the time of the click
    expect(api.calls.find((call) => call.route.startsWith('POST'))?.body).toEqual({ input: { article_id: 12 }, version: 4 })
  })

  it('shows the JSON and the version history, and an earlier version read-only', async () => {
    routes()
    const user = userEvent.setup()
    open('/library/workflows/article-coverage?view=history')

    const history = await screen.findByRole('table')
    expect(within(history).getAllByRole('row')).toHaveLength(5)
    await user.click(within(history).getByRole('link', { name: 'v1' }))

    expect(window.location.pathname).toBe('/library/workflows/article-coverage/versions/1')
    expect(await screen.findByText(/You're viewing version 1 of 4/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Edit from this version' })).toHaveAttribute(
      'href',
      '/library/workflows/article-coverage/edit?from=1',
    )
    await user.click(screen.getByRole('link', { name: 'JSON' }))
    expect(window.location.search).toBe('?view=json')
    expect(screen.getByLabelText('Definition JSON')).toHaveTextContent('"slug": "article-coverage"')
  })

  it('shows what each version changed from the one before it', async () => {
    routes({
      'GET /api/workflows/article-coverage/versions/4': () => ({ status: 200, body: version(4, { ...coverage, name: 'Renamed' }) }),
      'GET /api/workflows/article-coverage/versions/3': () => ({ status: 200, body: version(3) }),
    })
    const user = userEvent.setup()
    open('/library/workflows/article-coverage?view=history')

    expect(await screen.findByText('First version')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Changes from v3' }))

    const changes = await screen.findByRole('region', { name: 'Changes to the definition' })
    expect(changes.querySelector('del')).toHaveTextContent(`"name": ${JSON.stringify(coverage.name)}`)
    expect(changes.querySelector('ins')).toHaveTextContent('"name": "Renamed"')
    await user.click(screen.getByRole('button', { name: 'Hide changes' }))
    expect(screen.queryByRole('region', { name: 'Changes to the definition' })).not.toBeInTheDocument()
  })

  it('runs an earlier version with its inputs and opens the run', async () => {
    const run = { id: 77, workflow: 'article-coverage', workflow_version: 1, status: 'queued', steps: [], skill_versions: {}, started_by: 'local' } as unknown as WorkflowRun
    const api = routes({
      'POST /api/workflows/article-coverage/runs': (body) =>
        (body as { input: { article_id: number } }).input.article_id === 404
          ? { status: 422, body: { detail: { errors: ['input.article_id: Article 404 not found'] } } }
          : { status: 202, body: run },
      'GET /api/workflow-runs/77': () => ({ status: 200, body: { ...run, input: {}, steps: [], token_budget: 1, tokens_used: 0 } }),
      'GET /api/workflow-runs?workflow=article-coverage&article_id=12': () => ({ status: 200, body: [] }),
      'GET /api/worker': () => ({ status: 200, body: { alive: true, last_seen_at: null, queued: 1, running: 0, orphaned: 0 } }),
    })
    const user = userEvent.setup()
    open('/library/workflows/article-coverage/versions/1')

    await user.click(await screen.findByRole('button', { name: 'Run v1' }))
    const field = screen.getByLabelText('article_id')
    await user.type(field, 'abc')
    await user.click(screen.getByRole('button', { name: 'Queue a run of v1' }))
    expect(screen.getByText('Enter a whole number.')).toBeInTheDocument()
    expect(api.calls.some((call) => call.route.startsWith('POST'))).toBe(false)

    await user.clear(field)
    await user.type(field, '404')
    await user.click(screen.getByRole('button', { name: 'Queue a run of v1' }))
    expect(await screen.findByText('Article 404 not found')).toBeInTheDocument()
    expect(field).toHaveAttribute('aria-invalid', 'true')

    await user.clear(field)
    await user.type(field, '12')
    await user.click(screen.getByRole('button', { name: 'Queue a run of v1' }))
    expect(api.calls.filter((call) => call.route.startsWith('POST')).at(-1)?.body).toEqual({ input: { article_id: 12 }, version: 1 })
    expect(window.location.pathname).toBe('/workflow-runs/77')
  })

  it('says what triggers the workflow and which runs a trigger queued', async () => {
    const triggered = { ...coverage, trigger: { type: 'schedule', daily_at: '06:30', input: { article_id: 12 } } }
    const summaryOf = (id: number, trigger: WorkflowRun['trigger']) => ({
      id, workflow: 'article-coverage', workflow_version: 4, status: 'succeeded', input: { article_id: 12 }, queued_at: '2026-12-04T06:30:00Z',
      started_at: null, finished_at: null, current_step: null, tokens_used: 10, token_budget: 100, error: null, rerun_of: null, trigger,
    })
    routes({
      'GET /api/workflows/article-coverage': () => ({ status: 200, body: version(4, triggered) }),
      'GET /api/workflow-runs?workflow=article-coverage': () => ({
        status: 200,
        body: [summaryOf(9, { type: 'schedule', key: 'schedule:2026-12-04', fired_at: '2026-12-04T06:30:00Z' }), summaryOf(8, null)],
      }),
    })
    open('/library/workflows/article-coverage')
    expect(await screen.findByText('Runs every day at 06:30 UTC.')).toBeInTheDocument()

    open('/library/workflows/article-coverage?view=runs')
    const row = (await screen.findByRole('link', { name: '#9' })).closest('tr')!
    expect(within(row).getByText('Queued by the schedule (2026-12-04)')).toBeInTheDocument()
    expect(within(screen.getByRole('link', { name: '#8' }).closest('tr')!).queryByText(/Queued by/)).not.toBeInTheDocument()
  })

  it('lists the times a trigger started no run, with the reason, and says what it last did', async () => {
    const triggered = { ...coverage, trigger: { type: 'new_article', input: 'article_id' } }
    const held = {
      type: 'new_article', key: 'article:12', fired_at: '2026-12-04T06:30:00Z', status: 'deferred', run_id: null,
      detail: "This workflow's 10 triggered runs for today are used up.", article_title: 'ClickFix returns',
    }
    const started = { ...held, key: 'article:11', status: 'queued', run_id: 9, detail: null }
    const latest = vi.fn(() => ({ status: 200, body: [held] }))
    routes({
      'GET /api/workflows/article-coverage': () => ({ status: 200, body: version(4, triggered) }),
      'GET /api/workflows/article-coverage/trigger-fires?limit=1': latest,
      'GET /api/workflows/article-coverage/trigger-fires?limit=20&started=false': () => ({ status: 200, body: [held] }),
      'GET /api/workflow-runs?workflow=article-coverage': () => ({ status: 200, body: [] }),
    })
    const user = userEvent.setup()
    const page = open('/library/workflows/article-coverage')

    expect(await screen.findByText(/but started no run/)).toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: 'see why' }))

    const row = (await screen.findByRole('link', { name: 'New article #12' })).closest('tr')!
    expect(row).toHaveTextContent('ClickFix returns')
    expect(row).toHaveTextContent("This workflow's 10 triggered runs for today are used up.")
    expect(screen.getByText('No runs of this workflow yet.')).toBeInTheDocument()

    page.unmount()
    latest.mockReturnValue({ status: 200, body: [started as unknown as typeof held] })
    open('/library/workflows/article-coverage')
    const last = await screen.findByRole('link', { name: 'run #9' })
    expect(last).toHaveAttribute('href', '/workflow-runs/9')

    cleanup()
    latest.mockReturnValue({ status: 200, body: [{ ...held, type: 'schedule', key: 'schedule:2026-12-04' }] })
    open('/library/workflows/article-coverage')
    expect(await screen.findByText("It hasn't fired since the trigger was changed.")).toBeInTheDocument()
  })

  it('archives a workflow after saying what stops, and restores it from the archived list', async () => {
    let archived = false
    const triggered = { ...coverage, trigger: { type: 'schedule', daily_at: '06:30', input: { article_id: 12 } } }
    const current = () => ({ ...version(4, triggered), archived_at: archived ? '2026-12-10T18:00:00Z' : null, archived_by: archived ? 'local' : null })
    const api = routes({
      'GET /api/workflows/article-coverage': () => ({ status: 200, body: current() }),
      'GET /api/workflows/article-coverage/trigger-fires?limit=1': () => ({ status: 200, body: [] }),
      'GET /api/workflows?archived=true': () => ({ status: 200, body: archived ? [workflowSummary] : [] }),
      'GET /api/skills?archived=true': () => ({ status: 200, body: [] }),
      'POST /api/workflows/article-coverage/archive': () => { archived = true; return { status: 200, body: current() } },
      'POST /api/workflows/article-coverage/restore': () => { archived = false; return { status: 200, body: current() } },
    })
    const user = userEvent.setup()
    open('/library/workflows/article-coverage')

    await user.click(await screen.findByRole('button', { name: 'Archive' }))
    const panel = screen.getByRole('region', { name: 'Archive this workflow?' })
    expect(panel).toHaveTextContent('It stops starting by itself.')
    expect(api.calls.some((call) => call.route.startsWith('POST'))).toBe(false)
    await user.click(within(panel).getByRole('button', { name: 'Archive' }))

    expect(await screen.findByText('Archived')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Run' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Edit' })).not.toBeInTheDocument()

    await user.click(screen.getByRole('link', { name: '← Library' }))
    await user.click(await screen.findByRole('link', { name: 'Archived' }))
    expect(window.location.search).toBe('?archived=1')
    expect(await screen.findByRole('heading', { name: 'Workflows (1)' })).toBeInTheDocument()
    await user.type(screen.getByLabelText('Filter'), 'cov')
    expect(window.location.search).toBe('?archived=1&q=cov')
    await user.click(screen.getByRole('link', { name: 'Article coverage' }))
    await user.click(await screen.findByRole('button', { name: 'Restore' }))

    expect(await screen.findByRole('button', { name: 'Run' })).toBeInTheDocument()
  })

  it('does not offer to archive a skill a workflow uses', async () => {
    routes({
      'GET /api/skills/judge-coverage': () => ({ status: 200, body: { ...version(2), slug: 'judge-coverage', document: { instructions: 'Judge.', input_schema: { type: 'object' }, output_schema: { type: 'object' } } } }),
      'GET /api/skills/judge-coverage/versions': () => ({ status: 200, body: versions.slice(2) }),
    })
    const user = userEvent.setup()
    open('/library/skills/judge-coverage')

    await user.click(await screen.findByRole('button', { name: 'Archive' }))

    const panel = screen.getByRole('region', { name: 'Archive this skill?' })
    expect(panel).toHaveTextContent("It can't be archived while a workflow uses it: article-coverage.")
    expect(within(panel).queryByRole('button', { name: 'Archive' })).not.toBeInTheDocument()
  })

  it('says when a version does not exist', async () => {
    routes({
      'GET /api/workflows/article-coverage/versions/9': () => ({
        status: 404,
        body: { detail: { errors: ["Workflow 'article-coverage' has no version 9; the latest is version 4."] } },
      }),
    })
    open('/library/workflows/article-coverage/versions/9')

    expect(await screen.findByRole('alert')).toHaveTextContent('has no version 9; the latest is version 4.')
    expect(screen.getByRole('link', { name: 'Go to the latest version' })).toBeInTheDocument()
  })
})

describe('Skill page', () => {
  it('shows the instructions as text, the schemas as fields and which workflows use it', async () => {
    const document = {
      slug: 'judge-coverage', name: 'Judge coverage', description: 'Decides coverage.', model_tier: 'strong',
      instructions: 'First paragraph.\n\nSecond paragraph.', limits: { max_output_tokens: 3000 },
      input_schema: { type: 'object', required: ['behaviour'], properties: { behaviour: { type: 'object' } } },
      output_schema: { type: 'object', properties: { verdict: { type: 'string', enum: ['covered', 'not_covered'] } } },
    }
    routes({
      'GET /api/skills/judge-coverage': () => ({ status: 200, body: { ...version(2, document), slug: 'judge-coverage', name: 'Judge coverage' } }),
      'GET /api/skills/judge-coverage/versions': () => ({ status: 200, body: versions.slice(2) }),
    })
    open('/library/skills/judge-coverage')

    expect(await screen.findByText(/First paragraph\.\s+Second paragraph\./)).toBeInTheDocument()
    expect(screen.queryByText(/\\n/)).not.toBeInTheDocument()
    expect(screen.getByText('strong model · up to 3,000 output tokens')).toBeInTheDocument()
    expect(screen.getByText('verdict').closest('li')).toHaveTextContent('one of covered, not_covered')
    expect(screen.getByText('behaviour').closest('li')).toHaveTextContent('required')
    expect(screen.getByRole('link', { name: 'article-coverage' })).toBeInTheDocument()
  })
})

const catalogTool: ToolInfo = {
  name: 'catalog_candidates', description: 'Finds rules in the catalog. Read-only.', for_agents: true,
  input_schema: { properties: {} }, output_schema: {}, data_query_version: null, kind: 'code', access: 'reads_platform', assistant: false,
}

describe('Agent steps', () => {
  const agentSkill: DefinitionSummary = {
    ...skill('judge-coverage-agent', 'strong', ['coverage-eval-agent']),
    allowed_tools: ['catalog_candidates'], max_turns: 6, max_step_tokens: 120000,
  }
  const agentDocument = {
    slug: 'judge-coverage-agent', name: 'Judge (agent)', description: 'Searches, then decides.', model_tier: 'strong',
    instructions: 'Search first.', allowed_tools: ['catalog_candidates'],
    limits: { max_output_tokens: 3000, max_turns: 6, max_step_tokens: 120000 },
    input_schema: { type: 'object', properties: {} }, output_schema: { type: 'object', properties: {} },
  }

  it('marks agent skills in the list and says what one may call', async () => {
    routes({
      'GET /api/tools': () => ({ status: 200, body: [catalogTool] }),
      'GET /api/skills': () => ({ status: 200, body: [...skills, agentSkill] }),
      'GET /api/skills/judge-coverage-agent': () => ({ status: 200, body: { ...version(1, agentDocument), slug: 'judge-coverage-agent', name: 'Judge (agent)' } }),
      'GET /api/skills/judge-coverage-agent/versions': () => ({ status: 200, body: versions.slice(3) }),
    })
    const user = userEvent.setup()
    open('/library')

    const row = (await screen.findByRole('link', { name: 'judge coverage-agent' })).closest('tr')!
    expect(row.closest('section')).toHaveAccessibleName('Agents (1)')
    expect(within(row).getAllByRole('cell').map((cell) => cell.textContent)).toEqual(['strong model', '1', 'Reads this platform', 'coverage-eval-agent', 'v2', expect.any(String)])
    expect(screen.getByRole('link', { name: 'judge coverage' }).closest('section')).toHaveAccessibleName(/^Skills/)

    await user.click(screen.getByRole('link', { name: 'judge coverage-agent' }))
    expect(await screen.findByText('strong model · up to 3,000 output tokens per turn')).toBeInTheDocument()
    expect(screen.getByText(/An agent: it may call catalog_candidates · up to 6 turns and 120,000 tokens\./)).toBeInTheDocument()
  })

  it('draws an agent step and says what its skill may call', async () => {
    const workflow = {
      ...coverage,
      steps: (coverage.steps as { id: string; steps?: { id: string }[] }[]).map((step) =>
        step.id === 'assess'
          ? { ...step, steps: step.steps!.map((sub) => (sub.id === 'judge' ? { ...sub, type: 'agent', skill: 'judge-coverage-agent' } : sub)) }
          : step,
      ),
    }
    routes({
      'GET /api/skills': () => ({ status: 200, body: [...skills, agentSkill] }),
      'GET /api/workflows/article-coverage': () => ({ status: 200, body: version(4, workflow) }),
    })
    const user = userEvent.setup()
    open('/library/workflows/article-coverage')

    const graph = await screen.findByLabelText(/Graph of Article coverage/)
    expect(within(graph).getByText('judge-coverage-agent v2 · strong model')).toBeInTheDocument()
    expect(within(graph).getByLabelText('Agent step judge in assess')).toBeInTheDocument()
    await user.click(within(graph).getByText('judge'))
    const panel = await screen.findByRole('complementary', { name: 'Step judge' })
    expect(within(panel).getByText('Agent running skill', { exact: false })).toBeInTheDocument()
    expect(within(panel).getByText('It may call catalog_candidates · up to 6 turns and 120,000 tokens.')).toBeInTheDocument()

    await user.keyboard('{Escape}')
    const details = screen.getByRole('complementary', { name: 'Workflow details' })
    expect(within(details).getByRole('link', { name: 'judge-coverage-agent v2 · strong model' })).toBeInTheDocument()
  })
})

describe('Definition editor', () => {
  it('puts problems on the line that caused them, saves a new version and says so', async () => {
    let saves = 0
    const api = routes({
      'PUT /api/workflows/article-coverage': () =>
        ++saves === 1
          ? { status: 422, body: { detail: { errors: ['steps.4.steps.1.input.candidates: expected list, got string', 'limits.nope: Extra inputs are not permitted'] } } }
          : { status: 201, body: version(5) },
    })
    const user = userEvent.setup()
    open('/library/workflows/article-coverage/edit?view=json')

    const text = (await screen.findByLabelText('Definition (JSON)')) as HTMLTextAreaElement
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    await user.type(text, ' ')
    await user.click(screen.getByRole('button', { name: 'Save' }))

    const heading = await screen.findByRole('heading', { name: '2 problems. Nothing was saved.' })
    expect(heading).toHaveFocus()
    const first = screen.getByText('assess › judge › input.candidates').closest('li')!
    expect(first).toHaveTextContent('expected list, got string')
    await user.click(within(first).getByRole('button', { name: /^Line \d+$/ }))
    expect(text).toHaveFocus()
    expect(text.value.slice(text.selectionStart, text.selectionEnd).trim()).toBe('"candidates": "$steps.candidates.output.candidates"')
    expect(screen.getByText('limits.nope').closest('li')).toHaveTextContent('(missing)')

    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Saved as version 5.')).toBeInTheDocument()
    expect(window.location.pathname).toBe('/library/workflows/article-coverage/edit') // saving stays in the editor
    expect(screen.getByText(/^From version 5\. Saving makes version 6/)).toBeInTheDocument()
    expect(screen.getByText('No changes yet.')).toBeInTheDocument()
    expect(api.calls.filter((call) => call.route.startsWith('PUT'))).toHaveLength(2)
  })

  it('reports a syntax error without asking the API, and an unchanged save', async () => {
    const api = routes({ 'PUT /api/workflows/article-coverage': () => ({ status: 200, body: version(4) }) })
    const user = userEvent.setup()
    open('/library/workflows/article-coverage/edit?view=json')

    const text = (await screen.findByLabelText('Definition (JSON)')) as HTMLTextAreaElement
    const original = text.value
    fireEvent.change(text, { target: { value: `${original}x` } })
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('heading', { name: '1 problem. Nothing was saved.' })).toHaveFocus()
    const problem = screen.getByText('Not valid JSON: unexpected text after the end of the document.').closest('li')!
    await user.click(within(problem).getByRole('button', { name: /^Line \d+$/ }))
    expect(text).toHaveFocus()
    expect(text.value.slice(text.selectionStart, text.selectionEnd)).toBe('}x') // the line with the problem is selected
    expect(api.calls.some((call) => call.route.startsWith('PUT'))).toBe(false)

    await user.click(screen.getByRole('button', { name: 'Format JSON' })) // still broken: nothing changes
    expect(text.value).toBe(`${original}x`)
    fireEvent.change(text, { target: { value: `${original} ` } })
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('status')).toHaveTextContent('No changes: identical to version 4, so nothing was saved.')
  })

  it('keeps an unsaved edit when the graph preview cannot draw it', async () => {
    routes()
    open('/library/workflows/article-coverage/edit?view=json')

    const text = (await screen.findByLabelText('Definition (JSON)')) as HTMLTextAreaElement
    expect(await screen.findByLabelText(/Graph of Article coverage/)).toBeInTheDocument()
    const broken = JSON.stringify({ ...coverage, steps: {} }, null, 2)
    vi.spyOn(console, 'error').mockImplementation(() => {}) // React reports the caught render error
    fireEvent.change(text, { target: { value: broken } })

    expect(await screen.findByText(/The graph can't be drawn until each step has the right shape/)).toBeInTheDocument()
    expect(screen.getByLabelText('Definition (JSON)')).toHaveValue(broken)

    fireEvent.change(text, { target: { value: JSON.stringify(coverage, null, 2) } }) // fixed: drawn again
    expect(await screen.findByLabelText(/Graph of Article coverage/)).toBeInTheDocument()
  })

  it('saves an earlier version unchanged as the newest', async () => {
    const api = routes({ 'PUT /api/workflows/article-coverage': () => ({ status: 201, body: version(5) }) })
    const user = userEvent.setup()
    open('/library/workflows/article-coverage/edit?from=1&view=json')

    expect(await screen.findByText(/You're editing version 1; the latest is version 4/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Save' }))

    expect(await screen.findByText('Saved as version 5.')).toBeInTheDocument()
    expect(window.location.pathname + window.location.search).toBe('/library/workflows/article-coverage/edit?view=json') // no longer ?from=1
    expect(api.calls.filter((call) => call.route.startsWith('PUT'))).toHaveLength(1)
  })

  it('asks before Back leaves an unsaved edit, and stays when told to', async () => {
    routes()
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    const user = userEvent.setup()
    open('/library/workflows/article-coverage/edit?view=json')

    await user.type(await screen.findByLabelText('Definition (JSON)'), ' ')
    act(() => {
      window.history.replaceState(null, '', '/library') // what Back does to the URL before the page hears of it
      window.dispatchEvent(new PopStateEvent('popstate'))
    })

    expect(confirm).toHaveBeenCalled()
    expect(window.location.pathname).toBe('/library/workflows/article-coverage/edit')
    expect(screen.getByLabelText('Definition (JSON)')).toBeInTheDocument()
  })

  it('asks before leaving an unsaved edit, and stays when told to', async () => {
    routes()
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    const user = userEvent.setup()
    open('/library/workflows/article-coverage/edit?view=json')

    await user.type(await screen.findByLabelText('Definition (JSON)'), ' ')
    await user.click(screen.getByRole('link', { name: 'Library' }))

    expect(confirm).toHaveBeenCalledWith('Discard your unsaved edit of article-coverage?')
    expect(window.location.pathname).toBe('/library/workflows/article-coverage/edit')
  })

  it('edits a skill’s instructions as text and refuses a new slug that already exists', async () => {
    routes({ 'GET /api/skills/new-skill': () => ({ status: 200, body: version(1) }) })
    const user = userEvent.setup()
    open('/library/new/skill?view=json')

    const instructions = await screen.findByLabelText('Instructions')
    expect(instructions).toHaveValue('Say what the model should do with its input, and what to return.')
    expect(screen.getByLabelText('Everything else (JSON)')).not.toHaveValue(expect.stringContaining('instructions'))
    await user.click(screen.getByRole('button', { name: 'Save' }))

    expect(await screen.findByText("'new-skill' already exists: open it to edit it, or choose another slug.")).toBeInTheDocument()
  })
})

describe('Tools', () => {
  const tool = (name: string, access: ToolInfo['access'], extra: Partial<ToolInfo> = {}): ToolInfo => ({
    name, description: `Does ${name}. More detail here.`, for_agents: false, input_schema: { properties: {} }, output_schema: {},
    data_query_version: null, kind: 'code', access, assistant: false, ...extra,
  })
  const tools = [
    tool('virustotal_lookup', 'outside_service'),
    tool('get_article', 'reads_platform', { for_agents: true }),
    tool('check_techniques', 'computes'),
    tool('list_library', 'reads_platform', { assistant: true }),
    tool('recent_rules', 'reads_platform', { kind: 'data_query', data_query_version: 2 }),
  ]

  it('lists built-in tools by reach, the assistant’s tucked away, and saved queries under their own heading', async () => {
    routes({ 'GET /api/tools': () => ({ status: 200, body: tools }) })
    open('/library')
    const section = (await screen.findByRole('heading', { name: 'Tools (3)' })).closest('section')!
    const names = within(section).getAllByRole('rowheader').map((cell) => cell.querySelector('code')!.textContent)
    expect(names).toEqual(['check_techniques', 'get_article', 'virustotal_lookup', 'list_library'])
    const row = within(section).getByRole('link', { name: 'get_article' }).closest('tr')!
    expect(row).toHaveTextContent('Does get_article.Reads this platformSteps and agents')
    expect(row).not.toHaveTextContent('More detail')
    expect(within(section).getByText("The library assistant's tools (1)").closest('details')).not.toHaveAttribute('open')
    expect(within(section).queryByText('recent_rules')).not.toBeInTheDocument()
  })

  it('says the tools could not load and still lists the rest', async () => {
    routes({ 'GET /api/tools': () => ({ status: 500, body: { detail: { errors: ['boom'] } } }) })
    open('/library')
    expect(await screen.findByRole('alert')).toHaveTextContent(/^Could not load the tools:/)
    expect(screen.getByRole('heading', { name: 'Workflows (1)' })).toBeInTheDocument()
  })

  it('shows a built-in tool’s page with what it touches, who may call it and who uses it', async () => {
    routes({
      'GET /api/tools/get_article': () => ({ status: 200, body: { ...tools[1], workflows: ['article-coverage'], skills: [] } }),
      'GET /api/tools/nope': () => ({ status: 404, body: { detail: { errors: ["Tool 'nope' not found."] } } }),
      'GET /api/tools/recent_rules': () => ({ status: 200, body: { ...tools[4], workflows: [], skills: [] } }),
      'GET /api/data-queries/recent_rules': () => ({ status: 404, body: { detail: { errors: ['gone'] } } }),
    })
    const user = userEvent.setup()
    open('/library/tools/get_article')
    expect(await screen.findByText('Built-in tool · Reads this platform · Steps and agents')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'get_article', level: 1 })).toBeInTheDocument()
    expect(screen.getByText(/^Reads this platform\. Reads this platform's articles/)).toBeInTheDocument()
    expect(screen.getByText("A workflow's fixed step may call it, and an agent skill may list it.")).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Library' })).toHaveAttribute('aria-current', 'page')
    await user.click(screen.getByRole('link', { name: 'article-coverage' }))
    expect(window.location.pathname).toBe('/library/workflows/article-coverage')

    cleanup()
    open('/library/tools/nope')
    expect(await screen.findByRole('alert')).toHaveTextContent('No tool is named nope.')

    cleanup()
    open('/library/tools/recent_rules')
    await vi.waitFor(() => expect(window.location.pathname).toBe('/library/data-queries/recent_rules'))
  })
})
