import type { CoverageReport, CoverageVerdict, WorkflowRun, WorkflowRunStatus, WorkflowStep } from '../api'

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
  items: { index: number; status: 'succeeded' | 'failed'; error: string | null; outputs: Record<string, unknown> }[]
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

export function reportOf(run: WorkflowRun): CoverageReport | undefined {
  return outputOf<CoverageReport>(run, 'report')
}

/** Catalog rules shown to the judge for one behaviour (the for_each item with the same index). */
export function candidatesFor(run: WorkflowRun, index: number): Candidate[] {
  const assess = outputOf<ForEachOutput>(run, 'assess')
  const item = assess?.items.find((entry) => entry.index === index)
  const found = item?.outputs.candidates as { candidates?: Candidate[] } | undefined
  return found?.candidates ?? []
}

export interface Progress {
  done: number // behaviours whose judging finished (or failed)
  total: number
}

/** How far the judging has got while the for_each runs; undefined before it starts. */
export function judgingProgress(run: WorkflowRun): Progress | undefined {
  const items = outputOf<{ items: unknown[] }>(run, 'techniques')?.items
  if (!items || !topStep(run, 'assess')) return undefined
  const finished = new Set(
    run.steps
      .filter((step) => step.item_key !== '' && step.status !== 'running')
      .filter((step) => step.step_id === 'judge' || step.status === 'failed')
      .map((step) => step.item_key),
  )
  return { done: finished.size, total: items.length }
}

function plural(count: number, word: string, many = `${word}s`): string {
  return `${count} ${count === 1 ? word : many}`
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
    default:
      return null
  }
}

/** Tokens a step used; a for_each's are its items' sub-steps. */
export function stepTokens(run: WorkflowRun, step: WorkflowStep): number {
  if (step.step_id !== 'assess') return step.tokens_used
  return run.steps.filter((sub) => sub.item_key !== '').reduce((sum, sub) => sum + sub.tokens_used, step.tokens_used)
}

/** The model a step used; a for_each's is the one its items' skill steps used. */
export function stepModel(run: WorkflowRun, step: WorkflowStep): string | null {
  if (step.step_id !== 'assess') return step.model
  return run.steps.find((sub) => sub.item_key !== '' && sub.model)?.model ?? null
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
