import { useState, type MouseEvent } from 'react'

import { describeError, startWorkflowRun, type Draft } from '../api'
import { definitionHref } from '../routes'

// proposal draft id → the run a click started, for this tab; SENT while the request is out (or if the page was left
// before it answered), so a card can't start a second run
const STARTED_KEY = 'library-assistant-started'
const SENT = 0

function loadStarted(): Record<string, number> {
  try {
    const stored: unknown = JSON.parse(sessionStorage.getItem(STARTED_KEY) ?? '{}')
    return stored && typeof stored === 'object' ? (stored as Record<string, number>) : {}
  } catch {
    return {}
  }
}

/** A run the assistant proposed: the workflow, the version and the exact input it would run with. Nothing runs until
 * Run is clicked, which goes through the normal run route with that version pinned; then it links to the run. */
export function RunProposal({ draft, go }: { draft: Draft; go: (event: MouseEvent<HTMLAnchorElement>, href: string) => void }) {
  const [runId, setRunId] = useState<number | null>(() => loadStarted()[String(draft.id)] ?? null)
  const [starting, setStarting] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const proposal = draft.document as { version?: unknown; input?: unknown }
  const version = typeof proposal.version === 'number' ? proposal.version : draft.base_version
  const input = proposal.input && typeof proposal.input === 'object' ? (proposal.input as Record<string, unknown>) : {}
  const entries = Object.entries(input)
  const workflowHref = definitionHref('workflow', draft.slug, version === null ? {} : { version })
  const newer = version !== null && draft.latest_version !== null && draft.latest_version > version

  const remember = (value: number | null) => {
    const started = loadStarted()
    if (value === null) delete started[String(draft.id)]
    else started[String(draft.id)] = value
    sessionStorage.setItem(STARTED_KEY, JSON.stringify(started))
  }
  const start = () => {
    setStarting(true)
    setFailure(null)
    remember(SENT)
    startWorkflowRun(draft.slug, input, version ?? undefined)
      .then((run) => {
        remember(run.id)
        setRunId(run.id)
      })
      .catch((error) => {
        remember(null)
        setFailure(`Not started: ${describeError(error)}`)
      })
      .finally(() => setStarting(false))
  }

  const runHref = runId === null ? '' : `/workflow-runs/${runId}`
  return (
    <li className="draft-row">
      <div>
        <p>
          <span className="muted">Run</span>{' '}
          <a href={workflowHref} onClick={(event) => go(event, workflowHref)}>
            <strong>{draft.name}</strong>
          </a>{' '}
          <code className="muted">{draft.slug}</code>
          {version !== null && ` · version ${version}`}
          {newer && <span className="warning"> · v{draft.latest_version} saved since; this runs v{version}, as proposed</span>}
        </p>
        <p className="small">
          {entries.length === 0
            ? 'No input.'
            : entries.map(([name, value], index) => (
                <span key={name}>
                  {index > 0 && ', '}
                  <code>{name}</code> = <code>{JSON.stringify(value)}</code>
                </span>
              ))}
        </p>
        {draft.note && <p className="muted small">{draft.note}</p>}
        {failure && (
          <p className="banner banner-error small" role="alert">
            {failure}
          </p>
        )}
      </div>
      {runId === null ? (
        <button type="button" onClick={start} disabled={starting} aria-label={`Run ${draft.name}`}>
          {starting ? 'Starting…' : 'Run'}
        </button>
      ) : runId === SENT ? (
        // Run was clicked and the page left before the answer: it may have started, so look rather than run again.
        <a className="button secondary" href={workflowHref} onClick={(event) => go(event, workflowHref)}>
          Start sent: see its runs
        </a>
      ) : (
        <a className="button secondary" href={runHref} onClick={(event) => go(event, runHref)}>
          Started: run #{runId}
        </a>
      )}
    </li>
  )
}
