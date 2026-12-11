import { useEffect, useState, type MouseEvent } from 'react'

import {
  ASSISTANT_WORKFLOW,
  describeError,
  getWorkerStatus,
  listDefinitions,
  searchWorkflowRuns,
  type DefinitionSummary,
  type ReviewStatus,
  type RunStatusFilter,
  type WorkflowRunSummary,
} from '../api'
import { formatDate } from '../format'
import { followLink } from '../routes'
import { NoWorker } from '../RunSections'
import { duration, isRunActive, RUN_STATUS_TEXT } from './coverage'
import { decisionLabel } from './decisions'
import { queuedBy } from './definitions'
import { parseRunsQuery, runsHref, type RunsQuery } from './runs'

const LIMIT = 50
const STATUS_TEXT: Record<RunStatusFilter, string> = {
  active: 'Active (queued or running)',
  attention: 'Needs attention',
  finished: 'Finished',
}

const DECISION_TEXT: Record<ReviewStatus, string> = { waiting: 'Waiting', approved: 'Approved', rejected: 'Rejected' }

const SUBJECT_VALUE = 80 // characters of one input value shown in the Subject column

/** What a run was about: its article (number and title), the assistant's message, or its other inputs in short. */
export function RunSubject({ run }: { run: WorkflowRunSummary }) {
  const articleId = typeof run.input.article_id === 'number' ? run.input.article_id : null
  if (articleId !== null) {
    return (
      <span className="run-subject-cell">
        Article #{articleId}
        {run.article_title && <span className="muted"> · {run.article_title}</span>}
      </span>
    )
  }
  const clip = (text: string) => (text.length > SUBJECT_VALUE ? `${text.slice(0, SUBJECT_VALUE)}…` : text)
  if (run.workflow === ASSISTANT_WORKFLOW && typeof run.input.message === 'string') {
    return <span className="run-subject-cell muted">“{clip(run.input.message)}”</span>
  }
  const trigger = queuedBy(run.trigger)
  const inputs = Object.entries(run.input).map(([key, value]) => `${key} ${clip(typeof value === 'string' ? value : JSON.stringify(value))}`)
  return <span className="run-subject-cell muted">{inputs.length > 0 ? inputs.join(' · ') : (trigger?.text ?? 'No input')}</span>
}

function statusText(run: WorkflowRunSummary, workerAlive: boolean | null): string {
  if (run.status === 'running') return run.current_step ? `Running: ${run.current_step}` : 'Running'
  if (run.status === 'queued') return workerAlive === false ? 'Queued, no worker running' : 'Queued'
  return RUN_STATUS_TEXT[run.status]
}

/**
 * Every library workflow's runs, newest first (`/workflow-runs`): what ran, on what, and how it ended, each opening on
 * its run page. The library assistant's own runs are left out unless chosen (each chat message is one); detection
 * pipeline runs are on their articles. The list refreshes while any run on it is queued or running.
 */
export function RunsPage({
  search,
  onNavigate,
  pollMs = 3000,
  waiting = null,
}: {
  search: string
  onNavigate: (href: string) => void
  pollMs?: number
  waiting?: number | null // decisions waiting across every run (the Runs tab's count)
}) {
  const query = parseRunsQuery(search)
  const [runs, setRuns] = useState<WorkflowRunSummary[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [workflows, setWorkflows] = useState<DefinitionSummary[]>([])
  const [workerAlive, setWorkerAlive] = useState<boolean | null>(null)
  const go = (event: MouseEvent<HTMLAnchorElement>, href: string) => followLink(event, () => onNavigate(href))
  const change = (next: Partial<RunsQuery>) => onNavigate(runsHref({ ...query, ...next }))

  // New filters start from "Loading", so the previous filter's rows never show under the new controls.
  const key = runsHref(query)
  const [shownKey, setShownKey] = useState(key)
  if (shownKey !== key) {
    setShownKey(key)
    setRuns(null)
    setError(null)
  }

  useEffect(() => {
    let current = true
    listDefinitions('workflow')
      .then((list) => current && setWorkflows(list))
      .catch(() => {}) // the filter falls back to the workflows on the list
    return () => {
      current = false
    }
  }, [])

  // Load the list, and while any run on it is queued or running load it again `pollMs` after each answer (never on a
  // clock, so a slow answer is never thrown away by the next request).
  const { workflow, status, decision, article } = query
  useEffect(() => {
    let current = true
    let timer: number | undefined
    let polling = false
    const load = () => {
      searchWorkflowRuns({
        workflow: workflow ?? undefined,
        status: status ?? undefined,
        decision: decision ?? undefined,
        articleId: article ?? undefined,
        limit: LIMIT,
      })
        .then((list) => {
          if (!current) return
          setRuns(list)
          setError(null)
          polling = list.some((run) => isRunActive(run))
          if (polling) {
            getWorkerStatus()
              .then((worker) => current && setWorkerAlive(worker.alive))
              .catch(() => current && setWorkerAlive(null))
          }
        })
        .catch((failure) => current && setError(describeError(failure))) // keeps polling if it was, to recover
        .finally(() => {
          if (current && polling) timer = window.setTimeout(load, pollMs)
        })
    }
    load()
    return () => {
      current = false
      window.clearTimeout(timer)
    }
  }, [workflow, status, decision, article, pollMs])

  const queued = runs?.filter((run) => run.status === 'queued').length ?? 0
  const names = new Map(workflows.map((definition) => [definition.slug, definition.name]))
  const choices = workflows.filter((definition) => definition.slug !== ASSISTANT_WORKFLOW)
  // A filter naming a workflow that isn't offered (deleted, or the list not loaded yet) still shows as chosen.
  const unlisted = workflow !== null && workflow !== ASSISTANT_WORKFLOW && !choices.some((definition) => definition.slug === workflow)
  const filtered = workflow !== null || status !== null || decision !== null || article !== null

  return (
    <section className="page runs-page">
      <div className="page-header">
        <h1>Workflow runs</h1>
        <p className="muted">
          Runs of library workflows, started by you, from the assistant's proposals, or by a schedule. Detection pipeline
          runs are on each article.
        </p>
      </div>

      <div className="queue-controls">
        <div className="field">
          <label htmlFor="runs-workflow">Workflow</label>
          <select id="runs-workflow" value={workflow ?? ''} onChange={(event) => change({ workflow: event.target.value || null })}>
            <option value="">All workflows</option>
            {choices.map((definition) => (
              <option key={definition.slug} value={definition.slug}>
                {definition.name}
              </option>
            ))}
            {unlisted && <option value={workflow}>{runs?.find((run) => run.workflow === workflow)?.workflow_name || workflow}</option>}
            <option value={ASSISTANT_WORKFLOW}>Library assistant (its messages)</option>
          </select>
        </div>
        <div className="field">
          <label htmlFor="runs-status">Status</label>
          <select
            id="runs-status"
            value={status ?? ''}
            onChange={(event) => change({ status: (event.target.value || null) as RunStatusFilter | null })}
          >
            <option value="">Any</option>
            {(Object.keys(STATUS_TEXT) as RunStatusFilter[]).map((value) => (
              <option key={value} value={value}>
                {STATUS_TEXT[value]}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="runs-decision">Decision</label>
          <select
            id="runs-decision"
            value={decision ?? ''}
            onChange={(event) => change({ decision: (event.target.value || null) as ReviewStatus | null })}
          >
            <option value="">Any</option>
            {(Object.keys(DECISION_TEXT) as ReviewStatus[]).map((value) => (
              <option key={value} value={value}>
                {DECISION_TEXT[value]}
              </option>
            ))}
          </select>
        </div>
        {article !== null && (
          <button type="button" className="secondary" onClick={() => change({ article: null })} aria-label={`Stop filtering by article #${article}`}>
            Article #{article} ×
          </button>
        )}
      </div>

      {waiting !== null && waiting > 0 && !filtered && (
        <p className="banner banner-info">
          {waiting === 1 ? '1 decision is waiting.' : `${waiting} decisions are waiting.`}{' '}
          <button type="button" className="link-button" onClick={() => change({ decision: 'waiting' })}>
            Show those runs
          </button>
        </p>
      )}
      {queued > 0 && workerAlive === false && (
        <NoWorker>
          {queued === 1 ? '1 run is' : `${queued} runs are`} waiting: no worker is running. Start one to run them:
        </NoWorker>
      )}
      {error && (
        <p className="banner banner-error" role="alert">
          Could not load runs: {error}
        </p>
      )}
      {runs === null && !error && <p className="muted">Loading runs…</p>}
      {runs !== null && runs.length === 0 &&
        (decision === 'waiting' && workflow === null && status === null && article === null ? (
          <p className="panel">No decisions are waiting.</p>
        ) : filtered ? (
          <div className="panel">
            <p>No runs match these filters.</p>
            <button type="button" className="secondary" onClick={() => onNavigate('/workflow-runs')}>
              Clear filters
            </button>
          </div>
        ) : (
          <p className="panel">
            No workflow runs yet. Start one from a workflow's page in the{' '}
            <a href="/library" onClick={(event) => go(event, '/library')}>
              Library
            </a>
            , or ask the assistant to propose one.
          </p>
        ))}
      {runs !== null && runs.length > 0 && (
        <>
          {runs.length === LIMIT && <p className="muted small">The newest {LIMIT} runs.</p>}
          <div className="table-wrap">
            <table aria-label="Workflow runs">
              <thead>
                <tr>
                  <th scope="col">Run</th>
                  <th scope="col">Workflow</th>
                  <th scope="col">Subject</th>
                  <th scope="col">Status</th>
                  <th scope="col">Queued</th>
                  <th scope="col">Took</th>
                </tr>
              </thead>
              <tbody>
                {runs.map((run) => {
                  const href = `/workflow-runs/${run.id}`
                  return (
                    <tr key={run.id}>
                      <th scope="row">
                        <a href={href} onClick={(event) => go(event, href)}>
                          #{run.id}
                        </a>
                      </th>
                      <td>{run.workflow_name || names.get(run.workflow) || run.workflow}</td>
                      <td>
                        <RunSubject run={run} />
                      </td>
                      <td>
                        <span className={`run-step-status status-${run.status}`}>{statusText(run, workerAlive)}</span>
                        {run.decision && (
                          <div className={run.decision.waiting > 0 ? 'decision-waiting small' : 'muted small'}>{decisionLabel(run.decision)}</div>
                        )}
                      </td>
                      <td className="small">
                        <span title={run.queued_at}>{formatDate(run.queued_at)}</span>
                        {queuedBy(run.trigger) && <div className="muted">{queuedBy(run.trigger)!.text}</div>}
                      </td>
                      <td className="small">{duration(run.started_at, run.finished_at) ?? '–'}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  )
}
