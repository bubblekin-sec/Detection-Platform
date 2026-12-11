import type { WorkflowRun, WorkflowStep } from '../api'
import { allSteps, type WorkflowDoc } from './definitions'
import { groupSteps, itemsOf } from './stepGroups'

/** Each step's status in a run, in words, with a tone as a second cue: what the canvas draws on its nodes. */
export interface RunMarks {
  marks: Record<string, string>
  tones: Record<string, string>
}

const ROW_WORD: Record<WorkflowStep['status'], [string, string]> = {
  running: ['Running', 'run-running'],
  succeeded: ['Done', 'run-done'],
  partially_succeeded: ['Done with errors', 'run-partial'],
  failed: ['Failed', 'run-failed'],
  skipped: ['Skipped', 'run-skipped'],
}

/**
 * The words on each node of `document` for `run`. `inVersion` holds the step ids of the run's own version when known:
 * a step added since gets no word. A step that never started says "Not run" once the run has ended. `stale`: the canvas
 * is no longer that version, so each word says which version it is from and loses its tone.
 */
export function runMarks(run: WorkflowRun, document: WorkflowDoc, inVersion: Set<string> | null, stale: boolean): RunMarks {
  const ended = !['queued', 'running'].includes(run.status)
  const marks: Record<string, string> = {}
  const tones: Record<string, string> = {}
  const groups = groupSteps(run.steps)
  const put = (id: string, word: string, tone: string) => {
    marks[id] = stale ? `${word} · v${run.workflow_version}` : word
    tones[id] = stale ? 'is-stale' : tone
  }
  for (const step of allSteps(document)) {
    if (inVersion && !inVersion.has(step.id)) continue
    const top = groups.find((group) => group.step.step_id === step.id)
    if (top) {
      const [word, tone] = ROW_WORD[top.step.status]
      const items = itemsOf(top.inside)
      if (step.type === 'for_each' && items.length > 0) {
        // A loop cut short (cancelled, out of budget) stores no counts: count the items that started instead.
        const output = top.step.output as { succeeded?: number; failed?: number } | null
        const counted = typeof output?.succeeded === 'number' && typeof output.failed === 'number'
        const failed = counted ? output.failed! : items.filter(([, rows]) => rows.some((row) => row.status === 'failed')).length
        const total = counted ? output.succeeded! + failed : items.length
        put(step.id, top.step.status === 'running' ? `Running · item ${items.length}` : `${word} · ${total} item${total === 1 ? '' : 's'}${failed > 0 ? `, ${failed} failed` : ''}`, tone)
      } else {
        put(step.id, word, tone)
      }
      continue
    }
    const rows = run.steps.filter((row) => row.step_id === step.id && row.item_key !== '')
    if (rows.length > 0) {
      const count = (status: WorkflowStep['status']) => rows.filter((row) => row.status === status).length
      const failed = count('failed')
      const skipped = count('skipped')
      if (rows.some((row) => row.status === 'running')) put(step.id, `Running · item ${Number(rows.at(-1)!.item_key) + 1}`, 'run-running')
      else if (failed > 0) put(step.id, `Failed · ${failed} of ${rows.length}`, 'run-failed')
      else if (skipped === rows.length) put(step.id, 'Skipped', 'run-skipped')
      else if (skipped > 0) put(step.id, `Done · ${skipped} of ${rows.length} skipped`, 'run-done')
      else put(step.id, 'Done', 'run-done')
      continue
    }
    if (ended) put(step.id, 'Not run', 'run-not-run')
  }
  return { marks, tones }
}

/** A word for the Runs button while its panel is hidden. */
export function runNote(run: WorkflowRun | null | undefined): string | null {
  if (!run) return null
  if (run.status === 'queued' || run.status === 'running') return run.status
  if (run.status === 'failed') return 'failed'
  return run.status === 'cancelled' ? 'cancelled' : 'done'
}
