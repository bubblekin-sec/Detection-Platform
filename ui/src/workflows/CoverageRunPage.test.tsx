import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it } from 'vitest'

import { App } from '../App'
import type { CoverageReport, WorkflowRun, WorkflowStep } from '../api'
import { fakeApi } from '../test/fakeApi'

afterEach(() => window.history.pushState(null, '', '/'))

const counts = { pending_review: 0, approved: 0, rejected: 0 }

function step(step_id: string, output: unknown, extra: Partial<WorkflowStep> = {}): WorkflowStep {
  return {
    step_id,
    item_key: '',
    status: 'succeeded',
    output,
    error: null,
    tokens_used: 0,
    model: null,
    reused_from: null,
    started_at: '2026-12-02T10:00:00Z',
    finished_at: '2026-12-02T10:00:02Z',
    trace: null,
    ...extra,
  }
}

const candidate = (id: string, title: string, relation = 'exact') => ({
  id,
  title,
  techniques: ['T1218.011'],
  query_language: 'kql',
  query: `DeviceProcessEvents | where FileName =~ "${id}"`,
  severity: 'high',
  relation,
  asked: 'T1218.011',
  matched: 'T1218.011',
  score: null,
})

const report: CoverageReport = {
  behaviours: [
    {
      index: 0,
      summary: 'rundll32 runs a DLL from C:\\Users\\Public',
      quote: 'rundll32.exe C:\\Users\\Public\\lnt.dll,StartW',
      techniques: ['T1218.011'],
      platform: 'windows',
      verdict: 'covered',
      reason: 'DET-0005 matches the Public folder.',
      rules: [{ id: 'DET-0005', title: 'Rundll32 from Public', query_language: 'kql', techniques: ['T1218.011'], coverage: 'full', reason: 'Path filter matches.' }],
      candidates: 2,
      dropped_rules: [],
      adjusted: null,
    },
    {
      index: 1,
      summary: 'curl downloads an executable',
      quote: 'curl.exe -s -o C:\\Users\\Public\\svc.exe',
      techniques: ['T1105'],
      platform: 'windows',
      verdict: 'not_covered',
      reason: 'Any download rule would see it.',
      rules: [],
      candidates: 3,
      dropped_rules: ['DET-9999'],
      adjusted: 'Judged covered, but it cited no rule that covers it.',
    },
    {
      index: 2,
      summary: 'reg save exports the SAM hive',
      quote: 'reg save HKLM\\SAM',
      techniques: ['T1003.002'],
      platform: null,
      verdict: 'not_assessed',
      reason: "Step 'judge' failed: the model is overloaded",
      rules: [],
      candidates: 0,
      dropped_rules: [],
      adjusted: null,
    },
  ],
  techniques: [
    { id: 'T1218.011', verdict: 'covered', behaviours: [0], unassessed: 0, rules: ['DET-0005'] },
    { id: 'T1105', verdict: 'not_covered', behaviours: [1], unassessed: 0, rules: [] },
    { id: 'T1003.002', verdict: 'not_assessed', behaviours: [2], unassessed: 1, rules: [] },
  ],
  counts: { covered: 1, partially_covered: 0, not_covered: 1, not_assessed: 1 },
}

const items = report.behaviours.map(({ summary, quote, techniques }) => ({ summary, quote, techniques }))

const run31: WorkflowRun = {
  id: 31,
  workflow: 'article-coverage',
  workflow_version: 1,
  skill_versions: { 'extract-behaviours': 1, 'judge-coverage': 2 },
  status: 'partially_succeeded',
  input: { article_id: 10 },
  started_by: 'local',
  queued_at: '2026-12-02T10:00:00Z',
  started_at: '2026-12-02T10:00:00Z',
  finished_at: '2026-12-02T10:01:05Z',
  current_step: 'report',
  tokens_used: 52000,
  token_budget: 400000,
  cancel_requested: false,
  error: null,
  rerun_of: null,
  steps: [
    step('article', { id: 10, title: 'Operation Paper Lantern', text: '…' }),
    step('extract', { behaviours: [...items, { summary: 'made up', quote: 'not there', techniques: [] }] }, { model: 'claude-opus-5-5', tokens_used: 4000 }),
    step('quotes', { verified: items, unverified: [{ summary: 'made up', quote: 'not there', techniques: [] }], unverified_count: 1, total: 4 }),
    step('techniques', { items, changes: ['item 0: T1085 is revoked, replaced by T1218.011'], replaced_count: 1, dropped_count: 0, attack_version: '18.1' }),
    step('assess', {
      items: [
        { index: 0, status: 'succeeded', error: null, outputs: { candidates: { candidates: [candidate('DET-0005', 'Rundll32 from Public'), candidate('DET-0006', 'Rundll32 no arguments', 'parent_technique')] } } },
        { index: 1, status: 'succeeded', error: null, outputs: { candidates: { candidates: [candidate('DET-0008', 'Certutil download')] } } },
        { index: 2, status: 'failed', error: "Step 'judge' failed: the model is overloaded", outputs: {} },
      ],
      succeeded: 2,
      failed: 1,
    }, { status: 'partially_succeeded' }),
    step('judge', { verdict: 'covered' }, { item_key: '0', model: 'claude-opus-5-5', tokens_used: 24000 }),
    step('judge', { verdict: 'covered' }, { item_key: '1', model: 'claude-opus-5-5', tokens_used: 24000 }),
    step('judge', null, { item_key: '2', status: 'failed', error: 'the model is overloaded' }),
    step('report', report),
  ],
}

/** run31 judged again, with the drafting loop: #1 not covered and drafted, #2 partly covered but its drafting failed. */
function drafted(save: unknown = { outcome: 'drafted', rule_id: 'r1', title: 'Curl writes to Public', errors: [], kql_status: 'ok', duplicate_of: null }): WorkflowRun {
  const judged: CoverageReport = {
    ...report,
    behaviours: [report.behaviours[0], report.behaviours[1], { ...report.behaviours[2], verdict: 'partially_covered', reason: 'Only the SYSTEM hive.' }],
    counts: { covered: 1, partially_covered: 1, not_covered: 1, not_assessed: 0 },
  }
  const sub = (id: string, key: string, output: unknown, extra: Partial<WorkflowStep> = {}) => step(id, output, { item_key: key, ...extra })
  return {
    ...run31,
    steps: [
      ...run31.steps.slice(0, 8),
      step('report', judged),
      step('drafts', { items: [], succeeded: 2, failed: 1 }, { status: 'partially_succeeded' }),
      sub('existing', '0', { needed: false, rule_id: null }),
      sub('write', '0', null, { status: 'skipped' }),
      sub('existing', '1', { needed: true, rule_id: null }),
      sub('write', '1', { title: 'Curl', sigma_yaml: 'title: Curl', rationale: 'r' }, { model: 'claude-opus-5-5', tokens_used: 3000 }),
      sub('check', '1', { valid: true, errors: [], title: 'Curl', logsource: null }),
      sub('fix', '1', null, { status: 'skipped' }),
      sub('save', '1', save),
      sub('existing', '2', { needed: true, rule_id: null }),
      sub('write', '2', null, { status: 'failed', error: 'The model is overloaded.' }),
    ],
  }
}

function routes(extra: Parameters<typeof fakeApi>[0] = {}) {
  return fakeApi({
    'GET /api/rules/counts': () => ({ status: 200, body: counts }),
    'GET /api/workflow-runs/31': () => ({ status: 200, body: run31 }),
    'GET /api/workflow-runs?workflow=article-coverage&article_id=10': () => ({ status: 200, body: [run31] }),
    ...extra,
  })
}

function openRun(path = '/workflow-runs/31') {
  window.history.pushState(null, '', path)
  return render(<App />)
}

describe('Coverage run page', () => {
  it('shows gaps first, explains lowered verdicts and failures, and retries the failed steps', async () => {
    const run32: WorkflowRun = { ...run31, id: 32, status: 'queued', rerun_of: 31, steps: [], finished_at: null, started_at: null, tokens_used: 0 }
    const api = routes({
      'POST /api/workflow-runs/31/rerun': () => ({ status: 202, body: run32 }),
      'GET /api/workflow-runs/32': () => ({ status: 200, body: run32 }),
      'GET /api/worker': () => ({ status: 200, body: { alive: true, last_seen_at: null, queued: 1, running: 0, orphaned: 0 } }),
    })
    const user = userEvent.setup()
    openRun()

    expect(await screen.findByRole('heading', { name: 'Coverage: Operation Paper Lantern', level: 1 })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '← Operation Paper Lantern' })).toHaveAttribute('href', '/articles/10')
    expect(screen.getByRole('link', { name: 'article-coverage v1' })).toHaveAttribute('href', '/library/workflows/article-coverage/versions/1')
    expect(screen.getByText(/run #31 · Finished with errors · 1 min 05 s · 52,000 of 400,000 tokens/)).toBeInTheDocument()

    const groups = screen.getAllByRole('heading', { level: 3 }).map((heading) => heading.textContent)
    expect(groups).toEqual(['Not covered (1)', 'Not assessed (1)', 'Covered (1)'])
    expect(screen.getByText('1 extracted behaviour was dropped (quote not in the article) and 1 technique id was corrected', { exact: false })).toBeInTheDocument()

    const gap = screen.getByText('curl downloads an executable').closest('li')!
    expect(within(gap).getByText('Verdict lowered')).toBeInTheDocument()
    expect(within(gap).getByText('Judged covered, but it cited no rule that covers it.')).toBeInTheDocument()
    expect(within(gap).queryByText('Any download rule would see it.')).not.toBeInTheDocument()
    expect(within(gap).getByText('Saw 3 rules, none would fire')).toBeInTheDocument()
    await user.click(within(gap).getByRole('button', { name: /Details/ }))
    expect(within(gap).getByText(/The judge cited DET-9999, which it wasn't shown/)).toBeInTheDocument()
    expect(within(gap).getByText('Verdict lowered. The judge said: “Any download rule would see it.”')).toBeInTheDocument()
    expect(within(gap).getByRole('heading', { name: 'Other rules it saw (1)' })).toBeInTheDocument()

    const failed = screen.getByText('reg save exports the SAM hive').closest('li')!
    expect(within(failed).getByText("Step 'judge' failed: the model is overloaded")).toBeInTheDocument()

    const covered = screen.getByText('rundll32 runs a DLL from C:\\Users\\Public').closest('li')!
    expect(within(covered).getByText(/full · Rundll32 from Public/)).toBeInTheDocument()

    expect(screen.getByText(/1 of 3 behaviours was not assessed because judging failed/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Retry failed steps' }))

    expect(window.location.pathname).toBe('/workflow-runs/32')
    expect(await screen.findByRole('link', { name: 'Re-run of #31' })).toHaveAttribute('href', '/workflow-runs/31')
    expect(api.calls.some((call) => call.route === 'POST /api/workflow-runs/31/rerun')).toBe(true)
  })

  it("lists an agent judge's tool calls and shows the rules its own searches found", async () => {
    const searched = candidate('DET-0040', 'Rundll32 StartW export', 'text')
    const trace = {
      turns: 3,
      stop: 'answered',
      calls: [
        { turn: 1, tool: 'draft_sigma_rule', input: { behaviour: 'x' }, status: 'refused', error: "Tool 'draft_sigma_rule' is not available to this step; available: catalog_candidates." },
        { turn: 2, tool: 'catalog_candidates', input: { text: 'rundll32 StartW' }, status: 'ok', output: { candidates: [searched] } },
      ],
    }
    const agentReport: CoverageReport = {
      ...report,
      behaviours: [
        { ...report.behaviours[0], rules: [...report.behaviours[0].rules, { id: 'DET-0040', title: 'Rundll32 StartW export', query_language: 'kql', techniques: ['T1218.011'], coverage: 'full', reason: 'Export name.' }], candidates: 3 },
        ...report.behaviours.slice(1),
      ],
    }
    const assess = run31.steps[4].output as { items: { index: number }[] }
    const agentRun: WorkflowRun = {
      ...run31,
      steps: run31.steps.map((s) =>
        s.step_id === 'assess'
          ? { ...s, output: { ...assess, items: assess.items.map((item) => (item.index === 0 ? { ...item, traces: { judge: trace } } : item)) } }
          : s.step_id === 'report'
            ? { ...s, output: agentReport }
            : s,
      ),
    }
    routes({ 'GET /api/workflow-runs/31': () => ({ status: 200, body: agentRun }) })
    const user = userEvent.setup()
    openRun()

    const covered = (await screen.findByText('rundll32 runs a DLL from C:\\Users\\Public')).closest('li')!
    await user.click(within(covered).getByRole('button', { name: /Details/ }))

    expect(within(covered).getByRole('heading', { name: "Judge's tool calls (2)" })).toBeInTheDocument()
    expect(within(covered).getByText('3 turns, answered.')).toBeInTheDocument()
    const calls = within(within(covered).getByRole('list', { name: "Judge's tool calls" })).getAllByRole('listitem')
    expect(calls.map((call) => call.textContent)).toEqual([
      `draft_sigma_rule {"behaviour":"x"} → refused: not a tool this step may call: Tool 'draft_sigma_rule' is not available to this step; available: catalog_candidates.`,
      'catalog_candidates {"text":"rundll32 StartW"} → 1 rule',
    ])
    const cited = within(covered).getByText('Export name.').closest('li')!
    expect(within(cited).getByText('Show query')).toBeInTheDocument()
  })

  it('rolls the verdicts up by technique and links back to the behaviours', async () => {
    routes()
    const user = userEvent.setup()
    openRun()

    await user.click(await screen.findByRole('button', { name: 'By technique' }))
    expect(window.location.search).toBe('?by=technique')
    const rows = screen.getAllByRole('row').slice(1).map((row) => within(row).getByRole('rowheader').textContent)
    expect(rows).toEqual(['T1105', 'T1003.002', 'T1218.011'])
    expect(within(screen.getByRole('table')).getByText('1 not assessed')).toBeInTheDocument()

    await user.click(screen.getByRole('link', { name: '#2' }))
    expect(window.location.search).toBe('')
    expect(await screen.findByRole('heading', { name: 'Not covered (1)' })).toBeInTheDocument()
  })

  it('shows judging progress while the run is going, and no verdicts yet', async () => {
    const running: WorkflowRun = {
      ...run31,
      status: 'running',
      current_step: 'judge',
      finished_at: null,
      steps: [...run31.steps.slice(0, 4), step('assess', null, { status: 'running', finished_at: null }), run31.steps[5]],
    }
    routes({
      'GET /api/workflow-runs/31': () => ({ status: 200, body: running }),
      'GET /api/worker': () => ({ status: 200, body: { alive: true, last_seen_at: null, queued: 0, running: 1, orphaned: 0 } }),
    })
    openRun()

    expect(await screen.findByText('Judging behaviour 2 of 3')).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: 'Behaviours judged' })).toHaveAttribute('value', '1')
    expect(screen.getByText('Verdicts appear when the report step finishes.')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Steps' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { level: 3 })).not.toBeInTheDocument()
  })

  it('says where a failed run stopped, such as a spent token budget', async () => {
    const failed: WorkflowRun = {
      ...run31,
      status: 'failed',
      current_step: null, // the engine clears it when a run ends
      error: "Token budget spent: 400100 of 400000 tokens used before step 'judge'.",
      // as the engine leaves it: the for_each row closed as failed when the run ended
      steps: [...run31.steps.slice(0, 4), step('assess', null, { status: 'failed', error: 'The run ended before this step finished.' })],
    }
    routes({ 'GET /api/workflow-runs/31': () => ({ status: 200, body: failed }) })
    openRun()

    expect(await screen.findByRole('alert')).toHaveTextContent(
      "Stopped at judge coverage. Token budget spent: 400100 of 400000 tokens used before step 'judge'.",
    )
    expect(screen.getByRole('button', { name: 'Retry failed steps' })).toBeEnabled()
  })

  it('names the step that failed', async () => {
    const failed: WorkflowRun = {
      ...run31,
      status: 'failed',
      current_step: null,
      error: "Step 'extract' failed: LLM_PROVIDER is 'offline', so no model was called.",
      steps: [run31.steps[0], { ...run31.steps[1], status: 'failed', output: null, error: "LLM_PROVIDER is 'offline', so no model was called." }],
    }
    routes({ 'GET /api/workflow-runs/31': () => ({ status: 200, body: failed }) })
    openRun()

    expect(await screen.findByRole('alert')).toHaveTextContent(/^Stopped at extract behaviours\. Step 'extract' failed/)
    expect(screen.getByRole('heading', { name: 'Steps' })).toBeInTheDocument()
  })

  it('offers one Cancel for a queued run', async () => {
    routes({
      'GET /api/workflow-runs/31': () => ({ status: 200, body: { ...run31, status: 'queued', steps: [], finished_at: null } }),
      'GET /api/worker': () => ({ status: 200, body: { alive: false, last_seen_at: null, queued: 1, running: 0, orphaned: 0 } }),
    })
    openRun()

    expect(await screen.findByText('No worker is running')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Cancel run' })).toHaveLength(1)
  })

  it('shows the rule drafted for each gap with its review status, and why a gap got none', async () => {
    routes({
      'GET /api/workflow-runs/31': () => ({ status: 200, body: drafted() }),
      'GET /api/rules?article_id=10': () => ({ status: 200, body: [{ id: 'r1', title: 'Curl writes to Public', status: 'approved' }] }),
    })
    openRun()

    const gap = (await screen.findByText('curl downloads an executable')).closest('li')!
    expect(await within(gap).findByText(/· Approved/)).toBeInTheDocument()
    expect(within(gap).getByRole('link', { name: 'Curl writes to Public' })).toHaveAttribute('href', '/articles/10?view=rules')
    const partial = screen.getByText('reg save exports the SAM hive').closest('li')!
    expect(within(partial).getByText('No draft rule: The model is overloaded.')).toBeInTheDocument()
    const covered = screen.getByText('rundll32 runs a DLL from C:\\Users\\Public').closest('li')!
    expect(within(covered).queryByText(/Draft/)).not.toBeInTheDocument()

    expect(screen.getByText(/1 gap of 2 got a draft rule/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: "Review the article's rules →" })).toHaveAttribute('href', '/articles/10?view=rules')
    const outcome = screen.getByText(/got no draft rule because drafting failed/)
    expect(outcome).toHaveTextContent(/^1 gap got no draft rule because drafting failed\. Finished steps are reused/)
  })

  it('says when a draft was not saved because its Sigma stayed invalid', async () => {
    const invalid = { outcome: 'invalid', rule_id: null, title: 'Curl', errors: ['detection: missing condition'], kql_status: null, duplicate_of: null }
    routes({
      'GET /api/workflow-runs/31': () => ({ status: 200, body: drafted(invalid) }),
      'GET /api/rules?article_id=10': () => ({ status: 200, body: [] }),
    })
    openRun()

    const gap = (await screen.findByText('curl downloads an executable')).closest('li')!
    expect(within(gap).getByText('Draft not saved: its Sigma is invalid (detection: missing condition).')).toBeInTheDocument()
    expect(screen.getByText('No gap got a draft rule.')).toBeInTheDocument()
  })

  it('points an older run at the newest one for the same article', async () => {
    routes({
      'GET /api/workflow-runs?workflow=article-coverage&article_id=10': () => ({ status: 200, body: [{ ...run31, id: 40 }, run31] }),
    })
    openRun()

    expect(await screen.findByRole('link', { name: 'run #40 →' })).toHaveAttribute('href', '/workflow-runs/40')
    // a run is re-run only once: carry on from the newer one
    expect(screen.getByText(/Continue from the newer run\./)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retry failed steps' })).not.toBeInTheDocument()
  })

  it('shows another workflow’s run by its name, its result formatted by shape, and each step by what it ran', async () => {
    const briefing = {
      summary: 'A loader ran rundll32 from a public folder, dumped LSASS and beaconed to a server on port 4444 over several days.',
      techniques: ['T1218.011', 'T1003.001'],
      iocs: [{ type: 'ip', value: '203.0.113.50', role: 'command-and-control server' }],
      analyst_actions: [],
    }
    const other: WorkflowRun = {
      ...run31,
      id: 52,
      workflow: 'soc-briefing-iocs',
      workflow_name: 'SOC briefing with IOCs',
      article_title: 'Operation Paper Lantern',
      workflow_version: 3,
      skill_versions: { 'soc-briefing-iocs': 2 },
      status: 'succeeded',
      steps: [run31.steps[0], step('extract', { iocs: [] }), step('briefing', briefing, { model: 'claude-opus-5-5' })],
    }
    routes({
      'GET /api/workflow-runs/52': () => ({ status: 200, body: other }),
      'GET /api/workflow-runs?workflow=soc-briefing-iocs&article_id=10': () => ({ status: 200, body: [other] }),
      'GET /api/workflows/soc-briefing-iocs/versions/3': () => ({ status: 200, body: {
        slug: 'soc-briefing-iocs', name: 'SOC briefing with IOCs', version: 3, author: 'local', created_at: '2026-12-09T10:00:00Z',
        document: { steps: [
          { id: 'article', type: 'tool', tool: 'get_article' },
          { id: 'extract', type: 'skill', skill: 'extract-iocs' },
          { id: 'briefing', type: 'skill', skill: 'soc-briefing-iocs' },
        ] } } }),
    })
    const user = userEvent.setup()
    openRun('/workflow-runs/52')

    expect(await screen.findByRole('heading', { name: 'SOC briefing with IOCs', level: 1 })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /article #10 · Operation Paper Lantern/ })).toHaveAttribute('href', '/articles/10')
    expect(screen.getByRole('link', { name: 'soc-briefing-iocs v3' })).toHaveAttribute('href', '/library/workflows/soc-briefing-iocs/versions/3')
    expect(screen.getByRole('link', { name: 'All runs on this article' })).toHaveAttribute('href', '/workflow-runs?article=10')
    const result = await screen.findByRole('region', { name: 'Result' })
    expect(result).toHaveTextContent('From step briefing · skill soc-briefing-iocs v2 · claude-opus-5-5')
    expect(within(result).getByText(briefing.summary)).toBeInTheDocument() // prose, not a JSON string
    expect(within(result).getByRole('list', { name: 'Techniques' })).toHaveTextContent('T1218.011')
    const iocs = within(result).getByRole('table', { name: 'IOCs' })
    expect(within(iocs).getByRole('columnheader', { name: 'Role' })).toBeInTheDocument()
    expect(within(iocs).getByText('203.0.113.50')).toBeInTheDocument()
    expect(within(result).getByRole('heading', { name: 'Analyst actions (0)' })).toBeInTheDocument()
    expect(within(result).getByRole('region', { name: 'Analyst actions' })).toHaveTextContent('None')
    expect(within(result).queryByRole('link', { name: '203.0.113.50' })).not.toBeInTheDocument() // never a link

    await user.click(within(result).getByRole('button', { name: 'JSON' }))
    expect(within(result).getByLabelText('Result JSON')).toHaveTextContent('"value": "203.0.113.50"')

    // Steps are named by id and what they ran, not by the coverage check's words.
    expect(screen.queryByText('Extract behaviours')).not.toBeInTheDocument()
    expect(screen.getByText('skill extract-iocs')).toBeInTheDocument()
    expect(screen.queryByText(/gaps/i)).not.toBeInTheDocument()
  })

  it('never shows an earlier step’s output as a failed run’s result', async () => {
    const failed: WorkflowRun = {
      ...run31, id: 54, workflow: 'soc-briefing-iocs', workflow_name: 'SOC briefing with IOCs', status: 'failed',
      error: 'the model stopped',
      steps: [run31.steps[0], step('extract', { iocs: [] }), step('briefing', null, { status: 'failed', error: 'the model stopped' })],
    }
    routes({
      'GET /api/workflow-runs/54': () => ({ status: 200, body: failed }),
      'GET /api/workflow-runs?workflow=soc-briefing-iocs&article_id=10': () => ({ status: 200, body: [failed] }),
    })
    openRun('/workflow-runs/54')

    expect(await screen.findByRole('alert')).toHaveTextContent('Stopped at step briefing.')
    expect(screen.queryByRole('region', { name: 'Result' })).not.toBeInTheDocument()
  })

  it('names the step a running run of another workflow is on, without the coverage check’s words', async () => {
    const running: WorkflowRun = {
      ...run31, id: 55, workflow: 'soc-briefing-iocs', workflow_name: 'SOC briefing with IOCs', status: 'running',
      current_step: 'extract', finished_at: null, steps: [run31.steps[0]],
    }
    routes({
      'GET /api/workflow-runs/55': () => ({ status: 200, body: running }),
      'GET /api/workflow-runs?workflow=soc-briefing-iocs&article_id=10': () => ({ status: 200, body: [running] }),
      'GET /api/worker': () => ({ status: 200, body: { alive: true, last_seen_at: null, queued: 0, running: 1, orphaned: 0 } }),
    })
    openRun('/workflow-runs/55')

    expect(await screen.findByRole('status')).toHaveTextContent('Running step extract…')
    expect(screen.queryByText(/Extract behaviours/)).not.toBeInTheDocument()
    expect(screen.queryByText(/Verdicts/)).not.toBeInTheDocument()
  })

  it('shows a step called report as a result, keeps odd values as written, and runs the same version again', async () => {
    const output = {
      summary: 'Beaconing seen.',
      first_seen: '2026-13-01T00:00:00Z', // not a real time: shown as written, never a crash
      window: '2026-12-01T10:00Z to 2026-12-03T18:00Z',
      seen_at: '2026-12-01T10:00:00Z',
      port: 4444,
      bytes: 1250000,
    }
    const reported: WorkflowRun = {
      ...run31, id: 56, workflow: 'weekly-report', workflow_name: 'Weekly report', workflow_version: 2, status: 'succeeded',
      steps: [run31.steps[0], step('report', output)],
    }
    const api = routes({
      'GET /api/workflow-runs/56': () => ({ status: 200, body: reported }),
      'GET /api/workflow-runs?workflow=weekly-report&article_id=10': () => ({ status: 200, body: [reported] }),
      'GET /api/workflows/weekly-report/versions/2': () => ({ status: 500, body: { detail: 'boom' } }), // falls back to the last step
      'POST /api/workflows/weekly-report/runs': () => ({ status: 202, body: { ...reported, id: 57, status: 'queued' } }),
      'GET /api/workflow-runs/57': () => ({ status: 200, body: { ...reported, id: 57, status: 'queued', steps: [] } }),
      'GET /api/worker': () => ({ status: 200, body: { alive: true, last_seen_at: null, queued: 1, running: 0, orphaned: 0 } }),
    })
    const user = userEvent.setup()
    openRun('/workflow-runs/56')

    const result = await screen.findByRole('region', { name: 'Result' })
    expect(screen.queryByText(/Gaps/)).not.toBeInTheDocument()
    expect(result).toHaveTextContent('2026-13-01T00:00:00Z')
    expect(result).toHaveTextContent('2026-12-01T10:00Z to 2026-12-03T18:00Z')
    expect(result).toHaveTextContent('1 Dec 2026, 10:00 UTC')
    expect(result).toHaveTextContent('4444') // a port, not "4,444"
    expect(result).toHaveTextContent('1,250,000')

    await user.click(screen.getByRole('button', { name: 'Run v2 again' }))
    expect(api.calls.find((call) => call.route === 'POST /api/workflows/weekly-report/runs')?.body).toEqual({
      input: reported.input, version: 2,
    })
  })

  it('shows the result of a run whose last step is a for_each with a failed item', async () => {
    const partial: WorkflowRun = {
      ...run31, id: 58, workflow: 'enrich-iocs', workflow_name: 'Enrich IOCs', status: 'partially_succeeded',
      steps: [
        run31.steps[0],
        step('enrich', { items: [{ index: 0, status: 'succeeded' }, { index: 1, status: 'failed' }], succeeded: 1, failed: 1 },
          { status: 'partially_succeeded' }),
      ],
    }
    routes({
      'GET /api/workflow-runs/58': () => ({ status: 200, body: partial }),
      'GET /api/workflow-runs?workflow=enrich-iocs&article_id=10': () => ({ status: 200, body: [partial] }),
    })
    openRun('/workflow-runs/58')

    const result = await screen.findByRole('region', { name: 'Result' })
    expect(within(result).getByRole('table', { name: 'Items' })).toHaveTextContent('failed')
  })

  it('offers no Run again on the library assistant’s own runs', async () => {
    const reply: WorkflowRun = {
      ...run31, id: 59, workflow: 'assistant', workflow_name: 'Library assistant', status: 'succeeded',
      input: { message: 'hello', conversation: [] }, steps: [step('reply', { reply: 'Hi.' })],
    }
    routes({ 'GET /api/workflow-runs/59': () => ({ status: 200, body: reply }) })
    openRun('/workflow-runs/59')

    expect(await screen.findByRole('heading', { name: 'Library assistant', level: 1 })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /again/ })).not.toBeInTheDocument()
  })

  it('says which new article queued a triggered run and links to it', async () => {
    const triggered: WorkflowRun = {
      ...run31, id: 53, workflow: 'article-behaviours', status: 'succeeded', started_by: 'trigger',
      trigger: { type: 'new_article', key: 'article:10', fired_at: '2026-12-04T09:00:00Z' },
      steps: [run31.steps[0]],
    }
    routes({
      'GET /api/workflow-runs/53': () => ({ status: 200, body: triggered }),
      'GET /api/workflow-runs?workflow=article-behaviours&article_id=10': () => ({ status: 200, body: [triggered] }),
    })
    openRun('/workflow-runs/53')

    expect(await screen.findByRole('link', { name: 'Queued by new article #10' })).toHaveAttribute('href', '/articles/10')
  })
})
