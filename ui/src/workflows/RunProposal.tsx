import { useEffect, useState, type MouseEvent } from 'react'

import { ApiError, describeError, getArticle, startWorkflowRun, type Draft } from '../api'
import { definitionHref } from '../routes'
import { RUN_STATUS_TEXT } from './coverage'
import { useWorkflowRun } from './useWorkflowRun'

type ArticleTitle = { text: string } | { missing: true } | { failed: true }
/** Titles already loaded this session: a card shown again (the page reopened) doesn't fetch the article again. */
const TITLES = new Map<number, { text: string }>()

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

/** The run a started card follows: its status in words, and the way to its result. */
function StartedRun({ runId, go }: { runId: number; go: (event: MouseEvent<HTMLAnchorElement>, href: string) => void }) {
  const { run, workerGone } = useWorkflowRun(runId)
  const href = `/workflow-runs/${runId}`
  let status = 'Started'
  if (run) {
    if (run.status === 'queued') status = workerGone ? 'Queued, no worker running' : 'Queued, waiting for a worker'
    else if (run.status === 'running') status = run.current_step ? `Running: ${run.current_step}` : 'Running'
    else status = RUN_STATUS_TEXT[run.status]
  }
  const done = run?.status === 'succeeded' || run?.status === 'partially_succeeded'
  return (
    <div className="run-proposal-started">
      <p className="small" role="status">
        Run #{runId} · {status}
      </p>
      <a className={`button${done ? '' : ' secondary'}`} href={href} onClick={(event) => go(event, href)}>
        {done ? 'Open result →' : 'Open run'}
      </a>
    </div>
  )
}

/**
 * A run the assistant proposed: the workflow, the version and the exact input it would run with, and its status.
 * Nothing runs until Start run is clicked, which goes through the normal run route with that version pinned; the card
 * then follows the run, and links to its result when it finishes.
 */
export function RunProposal({
  draft,
  go,
  workerDown = false,
}: {
  draft: Draft
  go: (event: MouseEvent<HTMLAnchorElement>, href: string) => void
  workerDown?: boolean
}) {
  const [runId, setRunId] = useState<number | null>(() => loadStarted()[String(draft.id)] ?? null)
  const [starting, setStarting] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const proposal = draft.document as { version?: unknown; input?: unknown }
  const version = typeof proposal.version === 'number' ? proposal.version : draft.base_version
  const input = proposal.input && typeof proposal.input === 'object' ? (proposal.input as Record<string, unknown>) : {}
  const articleId = typeof input.article_id === 'number' ? input.article_id : null
  const others = Object.entries(input).filter(([name]) => name !== 'article_id')
  const workflowHref = definitionHref('workflow', draft.slug, version === null ? {} : { version })
  const newer = version !== null && draft.latest_version !== null && draft.latest_version > version

  // The article's title, so a wrong number is caught before any tokens are spent.
  const [title, setTitle] = useState<ArticleTitle | null>(articleId === null ? null : (TITLES.get(articleId) ?? null))
  useEffect(() => {
    if (articleId === null || TITLES.has(articleId)) return
    let current = true
    getArticle(articleId)
      .then((article) => {
        TITLES.set(articleId, { text: article.title })
        if (current) setTitle({ text: article.title })
      })
      .catch((error) => current && setTitle(error instanceof ApiError && error.status === 404 ? { missing: true } : { failed: true }))
    return () => {
      current = false
    }
  }, [articleId])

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

  return (
    <li className="draft-row run-proposal">
      <div>
        <p className="small muted">{runId === null ? 'Proposed run · Not started' : 'Proposed run'}</p>
        <p>
          <a href={workflowHref} onClick={(event) => go(event, workflowHref)}>
            <strong>{draft.name}</strong>
          </a>{' '}
          <code className="muted">{draft.slug}</code>
          {version !== null && ` · version ${version}`}
          {newer && <span className="warning"> · v{draft.latest_version} saved since; this runs v{version}, as proposed</span>}
        </p>
        {articleId !== null && (
          <p>
            On article #{articleId}
            {title === null
              ? ''
              : 'text' in title
                ? ` · ${title.text}`
                : 'missing' in title
                  ? ' · no such article: check the number before starting'
                  : " · its title couldn't be loaded"}
          </p>
        )}
        {others.length > 0 && (
          <p className="small">
            {others.map(([name, value], index) => (
              <span key={name}>
                {index > 0 && ', '}
                <code>{name}</code> = <code>{JSON.stringify(value)}</code>
              </span>
            ))}
          </p>
        )}
        {articleId === null && others.length === 0 && <p className="small muted">No input.</p>}
        {draft.note && <p className="muted small">{draft.note}</p>}
        {failure && (
          <p className="banner banner-error small" role="alert">
            {failure}
          </p>
        )}
      </div>
      {runId === null ? (
        <div className="run-proposal-start">
          <button type="button" onClick={start} disabled={starting} aria-label={`Start run of ${draft.name}`}>
            {starting ? 'Starting…' : 'Start run'}
          </button>
          <p className="small muted">
            {workerDown ? 'No worker is running: it would wait in the queue.' : 'Nothing runs until you start it.'}
          </p>
        </div>
      ) : runId === SENT ? (
        // Start was clicked and the page left before the answer: it may have started, so look rather than run again.
        <a className="button secondary" href={workflowHref} onClick={(event) => go(event, workflowHref)}>
          Start sent: see its runs
        </a>
      ) : (
        <StartedRun runId={runId} go={go} />
      )}
    </li>
  )
}
