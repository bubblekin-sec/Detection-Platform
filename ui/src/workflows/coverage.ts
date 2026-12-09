import { plural } from '../format'
import type {
  AgentCall,
  AgentCallStatus,
  AgentStop,
  AgentTrace,
  CoverageReport,
  CoverageVerdict,
  WorkflowRun,
  WorkflowRunStatus,
  WorkflowStep,
} from '../api'

/**
 * What the coverage run page reads from an `article-coverage` run (api/app/workflows/seed/article-coverage.workflow.json):
 * its steps' outputs, by step id. Steps outside a for_each have item_key ''.
 */

export type Behaviour = CoverageReport['behaviours'][number]

export interface Candidate {
  id: string
  title: string
  techniques: string[]
  query_language: string
  query: string
  severity: string
  relation: string // exact, parent_technique, sub_technique or text
}

interface ExtractedBehaviour {
  summary: string
  quote: string
  techniques: string[]
}

interface ForEachOutput {
  items: {
    index: number
    status: 'succeeded' | 'failed'
    error: string | null
    outputs: Record<string, unknown>
    traces?: Record<string, AgentTrace> // agent sub-steps only
  }[]
  succeeded: number
  failed: number
}

const ACTIVE: readonly WorkflowRunStatus[] = ['queued', 'running']

export function isRunActive(run: { status: WorkflowRunStatus } | null | undefined): boolean {
  return run ? ACTIVE.includes(run.status) : false
}

export const RUN_STATUS_TEXT: Record<WorkflowRunStatus, string> = {
  queued: 'Queued',
  running: 'Running',
  succeeded: 'Finished',
  partially_succeeded: 'Finished with errors',
  failed: 'Failed',
  cancelled: 'Cancelled',
}

export const STEP_LABELS: Record<string, string> = {
  article: 'Read article',
  extract: 'Extract behaviours',
  quotes: 'Verify quotes',
  techniques: 'Check techniques',
  assess: 'Judge coverage',
  candidates: 'Find catalog rules',
  judge: 'Judge coverage',
  report: 'Report',
  drafts: 'Draft rules for gaps',
  existing: 'Look for an earlier draft',
  write: 'Draft rule',
  check: 'Validate Sigma',
  fix: 'Repair rule',
  save: 'Save draft for review',
}

/** The steps inside each for_each. Both loops run per behaviour, so their items share keys ('0', '1', ...). */
const LOOP_STEPS: Record<string, readonly string[]> = {
  assess: ['candidates', 'judge'],
  drafts: ['existing', 'write', 'check', 'fix', 'save'],
}

function loopSteps(run: WorkflowRun, loop: string): WorkflowStep[] {
  const inside = LOOP_STEPS[loop] ?? []
  return run.steps.filter((step) => step.item_key !== '' && inside.includes(step.step_id))
}

export function stepLabel(stepId: string | null | undefined): string {
  if (!stepId) return 'the first step'
  return STEP_LABELS[stepId] ?? stepId
}

/** The run's result for a step outside any for_each. */
export function topStep(run: WorkflowRun, stepId: string): WorkflowStep | undefined {
  return run.steps.find((step) => step.step_id === stepId && step.item_key === '')
}

function outputOf<T>(run: WorkflowRun, stepId: string): T | undefined {
  const step = topStep(run, stepId)
  return step && (step.status === 'succeeded' || step.status === 'partially_succeeded') ? (step.output as T) : undefined
}

/**
 * Where a finished run stopped (the engine clears `current_step` when a run ends): its last failed top-level step, or
 * the step its error names ("before step 'judge'").
 */
export function stoppedAt(run: WorkflowRun): string | null {
  const failed = run.steps.filter((step) => step.item_key === '' && step.status === 'failed').at(-1)
  if (failed) return failed.step_id
  return /step '([^']+)'/.exec(run.error ?? '')?.[1] ?? run.current_step
}

export function articleTitle(run: WorkflowRun): string {
  const title = outputOf<{ title?: string }>(run, 'article')?.title
  if (title) return title
  return typeof run.input.article_id === 'number' ? `Article #${run.input.article_id}` : `run #${run.id}`
}

export function articleId(run: { input: Record<string, unknown> }): number | null {
  return typeof run.input.article_id === 'number' ? run.input.article_id : null
}

/**
 * The coverage report: the output of a step named `report` shaped like one (counts by verdict and a behaviours list).
 * Another workflow's step may be called `report` too; its output is a result, not a coverage report.
 */
export function reportOf(run: WorkflowRun): CoverageReport | undefined {
  const output = outputOf<unknown>(run, 'report')
  if (typeof output !== 'object' || output === null) return undefined
  const { counts, behaviours } = output as Record<string, unknown>
  const isCounts = typeof counts === 'object' && counts !== null && !Array.isArray(counts)
  return isCounts && Array.isArray(behaviours) ? (output as CoverageReport) : undefined
}

function assessed(run: WorkflowRun, index: number) {
  return outputOf<ForEachOutput>(run, 'assess')?.items.find((entry) => entry.index === index)
}

/**
 * Catalog rules shown to the judge for one behaviour (the for_each item with the same index): the search step's, then
 * any an agent judge found with its own successful tool calls, as the report counts them (workflow_engine/coverage.py).
 */
export function candidatesFor(run: WorkflowRun, index: number): Candidate[] {
  const item = assessed(run, index)
  const found = (item?.outputs.candidates as { candidates?: Candidate[] } | undefined)?.candidates ?? []
  const seen = new Set(found.map((candidate) => candidate.id))
  const searched = (item?.traces?.judge?.calls ?? []).flatMap((call) => (call.status === 'ok' ? searchResults(call) : []))
  return [...found, ...searched.filter((candidate) => !seen.has(candidate.id) && seen.add(candidate.id))]
}

function searchResults(call: AgentCall): Candidate[] {
  const candidates = (call.output as { candidates?: unknown } | undefined)?.candidates
  return Array.isArray(candidates) ? (candidates as Candidate[]) : []
}

/** An agent judge's turns and tool calls for one behaviour; null when the judge was a plain skill step. */
export function judgeTraceFor(run: WorkflowRun, index: number): AgentTrace | null {
  return assessed(run, index)?.traces?.judge ?? null
}

export const CALL_STATUS_TEXT: Record<AgentCallStatus, string> = {
  ok: 'done',
  error: 'failed',
  invalid_input: 'invalid arguments',
  refused: 'refused: not a tool this step may call',
  too_large: 'result too large',
}

export const STOP_TEXT: Record<AgentStop, string> = {
  answered: 'answered',
  turn_limit: 'stopped at its turn limit',
  token_limit: 'stopped at its token limit',
  budget: "stopped: the run's token budget was spent",
  cancelled: 'stopped: the run was cancelled',
  failed: 'failed',
}

/** One tool call in words: its arguments, compactly, and what came of it. */
export function callText(call: AgentCall): { input: string; result: string } {
  const input = JSON.stringify(call.input ?? {})
  const found = call.status === 'ok' && Array.isArray((call.output as { candidates?: unknown } | undefined)?.candidates)
  const result = found
    ? plural(searchResults(call).length, 'rule')
    : call.status === 'ok'
      ? CALL_STATUS_TEXT.ok
      : `${CALL_STATUS_TEXT[call.status]}${call.error ? `: ${call.error}` : ''}`
  return { input: input.length > 160 ? `${input.slice(0, 159)}…` : input, result }
}

export interface Progress {
  done: number // behaviours whose judging finished (or failed)
  total: number
}

/** Items of a loop that are done: their last step finished, or one of their steps failed. */
function finishedItems(run: WorkflowRun, loop: string, last: string): number {
  return new Set(
    loopSteps(run, loop)
      .filter((step) => step.status !== 'running')
      .filter((step) => step.step_id === last || step.status === 'failed')
      .map((step) => step.item_key),
  ).size
}

/** How far the judging has got while the for_each runs; undefined before it starts. */
export function judgingProgress(run: WorkflowRun): Progress | undefined {
  const items = outputOf<{ items: unknown[] }>(run, 'techniques')?.items
  if (!items || !topStep(run, 'assess')) return undefined
  return { done: finishedItems(run, 'assess', 'judge'), total: items.length }
}

/** How far drafting has got (every behaviour is looked at; only gaps are drafted); undefined before it starts. */
export function draftingProgress(run: WorkflowRun): Progress | undefined {
  const report = reportOf(run)
  if (!report || !topStep(run, 'drafts')) return undefined
  return { done: finishedItems(run, 'drafts', 'save'), total: report.behaviours.length }
}

/** What became of the rule drafted for one gap. */
export type DraftState =
  | { kind: 'drafting' } // not reached yet, or in progress
  | { kind: 'saved'; ruleId: string; title: string | null; earlier: boolean; duplicateOf: string | null }
  | { kind: 'invalid'; errors: string[] } // the Sigma failed validation even after the repair
  | { kind: 'failed'; error: string } // a drafting step failed; Retry failed steps tries again

interface SaveOutput {
  outcome: 'drafted' | 'already_drafted' | 'invalid'
  rule_id: string | null
  title: string | null
  errors: string[]
  duplicate_of: string | null
}

const GAPS: readonly CoverageVerdict[] = ['partially_covered', 'not_covered']

/** The draft for a behaviour (by its index in the report), or null when none was or will be drafted. */
export function draftFor(run: WorkflowRun, report: CoverageReport, index: number): DraftState | null {
  const position = report.behaviours.findIndex((behaviour) => behaviour.index === index)
  const behaviour = report.behaviours[position]
  if (!behaviour || !GAPS.includes(behaviour.verdict) || !topStep(run, 'drafts')) return null
  const steps = loopSteps(run, 'drafts').filter((step) => step.item_key === String(position))
  const failed = steps.find((step) => step.status === 'failed')
  if (failed) return { kind: 'failed', error: failed.error ?? `${stepLabel(failed.step_id)} failed.` }
  const save = steps.find((step) => step.step_id === 'save' && step.status === 'succeeded')?.output as SaveOutput | undefined
  if (save?.outcome === 'invalid') return { kind: 'invalid', errors: save.errors }
  if (save?.rule_id) {
    return { kind: 'saved', ruleId: save.rule_id, title: save.title, earlier: save.outcome === 'already_drafted', duplicateOf: save.duplicate_of }
  }
  const existing = steps.find((step) => step.step_id === 'existing' && step.status === 'succeeded')?.output as
    | { needed: boolean; rule_id: string | null }
    | undefined
  if (existing?.rule_id) return { kind: 'saved', ruleId: existing.rule_id, title: null, earlier: true, duplicateOf: null }
  return isRunActive(run) ? { kind: 'drafting' } : null
}


/** One line on what a step produced, for the run's step list. */
export function stepSummary(step: WorkflowStep): string | null {
  if (step.status !== 'succeeded' && step.status !== 'partially_succeeded') return null
  const output = step.output as Record<string, unknown> | null
  if (!output) return null
  switch (step.step_id) {
    case 'extract':
      return `${(output.behaviours as unknown[] | undefined)?.length ?? 0} found`
    case 'quotes':
      return `${output.unverified_count} of ${output.total} dropped`
    case 'techniques':
      return `${output.replaced_count} replaced, ${output.dropped_count} dropped`
    case 'assess': {
      const { succeeded, failed } = output as unknown as ForEachOutput
      return failed
        ? `${succeeded} of ${succeeded + failed} judged, ${failed} failed`
        : `${plural(succeeded, 'behaviour')} judged`
    }
    case 'report': {
      const counts = (output as unknown as CoverageReport).counts
      return `${counts.not_covered} not covered, ${counts.partially_covered} partly covered`
    }
    case 'drafts': {
      const { items, failed } = output as unknown as ForEachOutput
      const outcomes = items.map((item) => (item.outputs.save as SaveOutput | null | undefined)?.outcome)
      const drafted = outcomes.filter((outcome) => outcome === 'drafted').length
      const invalid = outcomes.filter((outcome) => outcome === 'invalid').length
      return [`${plural(drafted, 'rule')} drafted`, invalid > 0 && `${invalid} invalid`, failed > 0 && `${failed} failed`]
        .filter(Boolean)
        .join(', ')
    }
    default:
      return null
  }
}

/** Tokens a step used; a for_each's are its items' sub-steps. */
export function stepTokens(run: WorkflowRun, step: WorkflowStep): number {
  if (!(step.step_id in LOOP_STEPS) || step.item_key !== '') return step.tokens_used
  return loopSteps(run, step.step_id).reduce((sum, sub) => sum + sub.tokens_used, step.tokens_used)
}

/** The model a step used; a for_each's is the one its items' skill steps used. */
export function stepModel(run: WorkflowRun, step: WorkflowStep): string | null {
  if (!(step.step_id in LOOP_STEPS) || step.item_key !== '') return step.model
  return loopSteps(run, step.step_id).find((sub) => sub.model)?.model ?? null
}

export function duration(from: string | null, to: string | null): string | null {
  if (!from || !to) return null
  const seconds = Math.max(0, Math.round((new Date(to).getTime() - new Date(from).getTime()) / 1000))
  if (seconds < 60) return `${seconds} s`
  const minutes = Math.floor(seconds / 60)
  return `${minutes} min ${String(seconds % 60).padStart(2, '0')} s`
}

/** Behaviours whose quote wasn't found in the article, and technique ids replaced or dropped. */
export function corrections(run: WorkflowRun) {
  const quotes = outputOf<{ unverified: ExtractedBehaviour[]; unverified_count: number; total: number }>(run, 'quotes')
  const techniques = outputOf<{ changes: string[]; replaced_count: number; dropped_count: number; attack_version: string }>(
    run,
    'techniques',
  )
  return {
    extracted: quotes?.total,
    droppedQuotes: quotes?.unverified ?? [],
    techniqueChanges: techniques?.changes ?? [],
    techniqueFixes: (techniques?.replaced_count ?? 0) + (techniques?.dropped_count ?? 0),
    attackVersion: techniques?.attack_version,
  }
}

/** Gaps first: the order of the behaviour groups and the technique table. */
export const VERDICT_ORDER: readonly CoverageVerdict[] = ['not_covered', 'partially_covered', 'not_assessed', 'covered']

export const VERDICT_TEXT: Record<CoverageVerdict, string> = {
  covered: 'Covered',
  partially_covered: 'Partly covered',
  not_covered: 'Not covered',
  not_assessed: 'Not assessed',
}

export function groupByVerdict<T extends { verdict: CoverageVerdict }>(entries: T[]): [CoverageVerdict, T[]][] {
  return VERDICT_ORDER.map((verdict) => [verdict, entries.filter((entry) => entry.verdict === verdict)] as [CoverageVerdict, T[]]).filter(
    ([, group]) => group.length > 0,
  )
}

/** The run page's view, kept in the URL as `?by=technique`. */
export type CoverageView = 'behaviour' | 'technique'

export function parseCoverageView(search: string): CoverageView {
  return new URLSearchParams(search).get('by') === 'technique' ? 'technique' : 'behaviour'
}
