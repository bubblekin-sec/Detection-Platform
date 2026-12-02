import { useEffect, useState, type MouseEvent } from 'react'

import { COVERAGE_WORKFLOW, describeError, listWorkflowRuns } from '../api'
import { followLink } from '../routes'
import { judgingProgress, reportOf, RUN_STATUS_TEXT, stepLabel, stoppedAt } from './coverage'
import { useWorkflowRun } from './useWorkflowRun'

const DATE_FORMAT = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })

/**
 * The article's latest detection-coverage check (the `article-coverage` workflow) as one line on the article page:
 * its counts, or how far it has got, with a way to open it or start one.
 */
export function CoverageLine({
  articleId,
  onOpenRun,
  pollMs,
}: {
  articleId: number
  onOpenRun: (runId: number) => void
  pollMs?: number
}) {
  const [runId, setRunId] = useState<number | null | undefined>(undefined)
  const [listError, setListError] = useState<string | null>(null)
  useEffect(() => {
    let current = true
    listWorkflowRuns(COVERAGE_WORKFLOW, articleId)
      .then((runs) => current && setRunId(runs[0]?.id ?? null))
      .catch((failure) => {
        if (!current) return
        setRunId(null) // still allow starting one
        setListError(`Could not load coverage runs: ${describeError(failure)}`)
      })
    return () => {
      current = false
    }
  }, [articleId])

  const state = useWorkflowRun(runId, pollMs)
  const { run, active } = state

  async function check() {
    setListError(null)
    const started = await state.start(COVERAGE_WORKFLOW, { article_id: articleId })
    if (started) setRunId(started.id)
  }

  function open(event: MouseEvent<HTMLAnchorElement>, id: number) {
    followLink(event, () => onOpenRun(id))
  }

  let text: string
  let link: string | null = null
  if (runId === undefined || (runId !== null && run === undefined)) text = 'Loading…'
  else if (!run) text = 'Not checked yet.'
  else if (run.status === 'queued') {
    text = `Run #${run.id} queued.`
    link = 'Open run'
  } else if (run.status === 'running') {
    const progress = judgingProgress(run)
    text = progress
      ? `Run #${run.id} running: judging behaviour ${Math.min(progress.done + 1, progress.total)} of ${progress.total}.`
      : `Run #${run.id} running: ${stepLabel(run.current_step).toLowerCase()}.`
    link = 'Open run'
  } else {
    const report = reportOf(run)
    const when = DATE_FORMAT.format(new Date(run.finished_at ?? run.queued_at))
    if (report) {
      const { counts } = report
      const parts = [`${counts.not_covered} not covered`, `${counts.partially_covered} partly covered`, `${counts.covered} covered`]
      if (counts.not_assessed) parts.push(`${counts.not_assessed} not assessed`)
      text = `${parts.join(' · ')} · run #${run.id}, ${when}`
      link = 'Open report'
    } else {
      text =
        run.status === 'failed'
          ? `Run #${run.id} failed at ${stepLabel(stoppedAt(run)).toLowerCase()}, ${when}.`
          : `Run #${run.id} ${RUN_STATUS_TEXT[run.status].toLowerCase()}, ${when}.`
      link = 'Open run'
    }
  }

  const error = listError ?? state.error
  return (
    <section className="coverage-line" aria-label="Detection coverage">
      <span className="coverage-line-label">Coverage</span>
      <p className="coverage-line-text" role="status">
        {text}
      </p>
      {run && link && (
        <a className="button secondary" href={`/workflow-runs/${run.id}`} onClick={(event) => open(event, run.id)}>
          {link}
        </a>
      )}
      {runId !== undefined && !active && (
        <button type="button" className={run ? 'link-button' : undefined} onClick={() => void check()} disabled={state.busy}>
          {run ? 'Check again' : 'Check coverage'}
        </button>
      )}
      {error && (
        <p className="coverage-line-error" role="alert">
          {error}
        </p>
      )}
    </section>
  )
}
