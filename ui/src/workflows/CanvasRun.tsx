import { type FormEvent, type ReactNode, type RefObject } from 'react'

import type { WorkflowRun, WorkflowStep } from '../api'
import { useWorkerStatus } from '../articleRun'
import { formatNumber } from '../format'
import { followLink } from '../routes'
import { NoWorker, WorkerBanners } from '../RunSections'
import { duration, RUN_STATUS_TEXT } from './coverage'
import { decisionWords } from './decisions'
import { allSteps, type StepDoc, type WorkflowInputDoc } from './definitions'
import { OutputView } from './OutputView'
import type { RunValues } from './runInput'
import { RunInputs } from './RunInputs'
import { StepRow } from './RunSteps'
import { groupSteps } from './stepGroups'
import type { WorkflowRunState } from './useWorkflowRun'

const IDLE_WORKER_POLL_MS = 30_000

/** The result a run page shows: the last step, or the last one that ran when a `when` skipped it. */
function resultStep(run: WorkflowRun, steps: StepDoc[]): WorkflowStep | undefined {
  if (run.status !== 'succeeded' && run.status !== 'partially_succeeded') return undefined
  const top = run.steps.filter((step) => step.item_key === '')
  const ordered = steps.length > 0 ? steps.map(({ id }) => top.find((step) => step.step_id === id)) : top
  for (const step of ordered.toReversed()) {
    if (step?.status === 'skipped') continue
    return step && (step.status === 'succeeded' || step.status === 'partially_succeeded') ? step : undefined
  }
  return undefined
}

/** What the selected step did in the run, from the run's own version of the workflow. */
function StepDetail({ run, selected, version, ended }: { run: WorkflowRun; selected: string; version: StepDoc[] | null; ended: boolean }) {
  const defined = version ? allSteps({ steps: version }).find((step) => step.id === selected) : undefined
  const top = groupSteps(run.steps).find((group) => group.step.step_id === selected)
  const items = run.steps.filter((step) => step.step_id === selected && step.item_key !== '')
  let body: ReactNode
  if (top) {
    body = (
      <ol className="run-steps">
        <StepRow key={selected} run={run} step={top.step} inside={top.inside} defined={defined} coverage={false} open />
      </ol>
    )
  } else if (items.length > 0) {
    body = (
      <ol className="run-steps">
        {items.map((step) => (
          <StepRow key={`${selected}:${step.item_key}`} run={run} step={step} inside={[]} defined={defined} coverage={false} label={`Item ${Number(step.item_key) + 1}`} />
        ))}
      </ol>
    )
  } else if (version && !defined) {
    body = <p className="muted">Not in version {run.workflow_version}: added since this run.</p>
  } else {
    const stopped = run.steps.filter((step) => step.item_key === '' && step.status === 'failed').at(-1)?.step_id
    body = <p className="muted">{ended ? `Not run: the run stopped${stopped ? ` at ${stopped}` : ''}.` : 'Not started yet.'}</p>
  }
  return (
    <>
      <h3>
        Step <code>{selected}</code>
      </h3>
      {body}
    </>
  )
}

/**
 * Beside the canvas: the run this editor started (`?run=`), each step's part in it for the selected node, and the run
 * input to start the next one with. The full record is the run page.
 */
export function CanvasRun({
  slug,
  state,
  version,
  selected,
  triggerSelected = false,
  stale,
  staleText,
  unsaved,
  inputs,
  values,
  errors,
  formErrors,
  onValues,
  onRun,
  runLabel,
  runDisabled,
  headingRef,
  onNavigate,
}: {
  slug: string | null
  state: WorkflowRunState
  version: StepDoc[] | null // the run's own version's steps (useRunVersion), once loaded
  selected: string | null
  triggerSelected?: boolean // the trigger's node: what the run was given
  stale: boolean
  staleText: string
  unsaved: boolean // never saved: Run saves it as version 1 first
  inputs: WorkflowInputDoc[]
  values: RunValues
  errors: Record<string, string>
  formErrors: string[]
  onValues: (values: RunValues) => void
  onRun: () => void
  runLabel: string
  runDisabled: boolean
  headingRef: RefObject<HTMLHeadingElement | null>
  onNavigate: (href: string) => void
}) {
  const { run, active } = state
  // Without a run going, whether a worker is there changes rarely: checked when the view opens, then every 30 s.
  const idleWorker = useWorkerStatus(!active, IDLE_WORKER_POLL_MS)
  const ended = run ? !['queued', 'running'].includes(run.status) : false
  const result = run && version ? resultStep(run, version) : undefined
  const runHref = run ? `/workflow-runs/${run.id}` : null
  const allHref = slug ? `/workflow-runs?workflow=${encodeURIComponent(slug)}` : null
  const stoppedAt = run?.steps.filter((step) => step.item_key === '' && step.status === 'failed').at(-1)?.step_id
  const line = run && [
    `Run #${run.id}`,
    `v${run.workflow_version}`,
    run.status === 'running' && run.current_step ? `Running step ${run.current_step}…` : RUN_STATUS_TEXT[run.status],
    run.status === 'failed' && (stoppedAt ? `at ${stoppedAt}${run.error ? `: ${run.error}` : ''}` : run.error),
    decisionWords(run.decision),
    duration(run.started_at, run.finished_at),
    run.tokens_used > 0 && `${formatNumber(run.tokens_used)} tokens`,
  ]

  function submit(event: FormEvent) {
    event.preventDefault()
    onRun()
  }

  return (
    <section className="panel canvas-inspector canvas-run" aria-labelledby="canvas-run-heading">
      <h2 id="canvas-run-heading" tabIndex={-1} ref={headingRef}>
        Runs
      </h2>
      {unsaved && <p className="muted small">Not saved yet. Run saves it as version 1 first.</p>}
      {run && active ? (
        <WorkerBanners
          status={run.status}
          step={run.current_step ?? 'its first step'}
          worker={state.worker}
          workerGone={state.workerGone}
          cancelling={state.busy}
          onCancel={state.cancel}
          afterCancel="run it again"
        />
      ) : (
        idleWorker &&
        !idleWorker.alive && (
          <NoWorker>
            <strong>No worker is running</strong>: a run you start waits until one starts.
          </NoWorker>
        )
      )}
      {state.error && (
        <p className="banner banner-error" role="alert">
          {state.error}
        </p>
      )}
      {run && stale && <p className="banner banner-info">{staleText}</p>}
      {run && (
        <div className="canvas-run-line">
          <p role="status">{line?.filter(Boolean).join(' · ')}</p>
          <p className="small">
            <a href={runHref!} onClick={(event) => followLink(event, () => onNavigate(runHref!))}>
              {run.decision && run.decision.waiting > 0 ? 'Decide on the run page →' : 'Open run page →'}
            </a>
            {run.status === 'running' && !state.workerGone && !run.cancel_requested && (
              <>
                {' '}
                <button type="button" className="secondary" onClick={state.cancel} disabled={state.busy}>
                  Cancel run
                </button>
              </>
            )}
          </p>
        </div>
      )}
      {run &&
        (selected ? (
          <StepDetail run={run} selected={selected} version={version} ended={ended} />
        ) : triggerSelected ? (
          <>
            <h3>Trigger</h3>
            {Object.keys(run.input).length === 0 ? (
              <p className="muted">The run was given no input.</p>
            ) : (
              <>
                <p className="muted small">What the run was given:</p>
                <OutputView value={run.input} />
              </>
            )}
          </>
        ) : (
          <>
            <p className="muted">Select a step on the canvas to see what it was given and what it returned.</p>
            {result && (
              <details className="run-step-output">
                <summary className="small">Show result</summary>
                <div>
                  <OutputView value={result.output} />
                </div>
              </details>
            )}
          </>
        ))}
      <form className="canvas-run-input" onSubmit={submit} aria-label="Run input" noValidate>
        <h3>Run input</h3>
        <RunInputs inputs={inputs} values={values} errors={errors} onChange={onValues} />
        {formErrors.length > 0 && (
          <div className="form-error" role="alert">
            <ul>
              {formErrors.map((message) => (
                <li key={message}>{message}</li>
              ))}
            </ul>
          </div>
        )}
        <div className="form-actions">
          <button type="submit" disabled={runDisabled}>
            {runLabel}
          </button>
        </div>
      </form>
      {allHref && (
        <p className="muted small">
          <a href={allHref} onClick={(event) => followLink(event, () => onNavigate(allHref))}>
            All runs of this workflow
          </a>
        </p>
      )}
    </section>
  )
}
