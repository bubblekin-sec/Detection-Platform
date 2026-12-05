import { useEffect, useState, type MouseEvent } from 'react'

import { describeError, getDraft, listTools, type Draft } from '../api'
import { formatDate } from '../format'
import { followLink } from '../routes'
import type { SchemaDoc } from './definitions'
import { GraphBoundary } from './GraphBoundary'
import { SchemaFields } from './SchemaList'

/** A tool request's document, as `request_tool` stores it (workflow_engine/assistant_tools.py). */
interface ToolRequestDoc {
  name?: string
  purpose?: string
  input_schema?: SchemaDoc
  output_schema?: SchemaDoc
  example?: { input?: unknown; output?: unknown }
  considered?: { tool?: string; why_not?: string }[]
  reaches?: string
  writes?: boolean
}

/**
 * What Copy JSON hands to a developer: the specification with where it came from, since the copy travels without this
 * page and the text in it was written by a model.
 */
function requestForHandoff(draft: Draft): Record<string, unknown> {
  return {
    written_by: 'library assistant (model-written: review before building)',
    request_id: draft.id,
    requested_by: draft.author,
    run_id: draft.run_id,
    created_at: draft.created_at,
    note: draft.note,
    ...draft.document,
  }
}

/**
 * A tool the library assistant asked for (`/library/tool-requests/:id`): the specification a developer needs to
 * build it. Read-only. A request registers nothing, so the page says whether a tool of that name exists yet.
 */
export function ToolRequestPage({ id, onNavigate }: { id: number; onNavigate: (href: string) => void }) {
  const [draft, setDraft] = useState<Draft | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [registered, setRegistered] = useState<boolean | 'unknown' | null>(null) // null: still checking
  const [copied, setCopied] = useState<'no' | 'yes' | 'failed'>('no')

  useEffect(() => {
    let current = true
    getDraft(id)
      .then((found) => {
        if (!current) return
        if (found.kind !== 'tool_request') {
          setError(`Draft #${id} is the ${found.kind} '${found.slug}', not a tool request. Open it from the assistant.`)
          return
        }
        setDraft(found)
        listTools()
          .then((tools) => current && setRegistered(tools.some((tool) => tool.name === found.slug)))
          .catch(() => current && setRegistered('unknown')) // the request is still worth reading without it
      })
      .catch((failure) => current && setError(`Tool request #${id} could not be loaded: ${describeError(failure)}`))
    return () => {
      current = false
    }
  }, [id])

  const go = (event: MouseEvent<HTMLAnchorElement>, href: string) => followLink(event, () => onNavigate(href))
  const back = (
    <a className="back-link" href="/library/assistant" onClick={(event) => go(event, '/library/assistant')}>
      ← Library assistant
    </a>
  )
  if (error || !draft) {
    return (
      <article className="page">
        {back}
        <h1>Tool request</h1>
        {error ? (
          <p className="banner banner-error" role="alert">
            {error}
          </p>
        ) : (
          <p className="muted">Loading tool request #{id}…</p>
        )}
      </article>
    )
  }

  const runHref = draft.run_id === null ? null : `/workflow-runs/${draft.run_id}`
  function copy() {
    const text = JSON.stringify(requestForHandoff(draft!), null, 2)
    const written = navigator.clipboard?.writeText(text)
    if (!written) setCopied('failed')
    else written.then(() => setCopied('yes'), () => setCopied('failed'))
  }
  return (
    <article className="page tool-request">
      <div className="page-header page-header-row">
        <div>
          {back}
          <h1>
            Tool request: <code>{draft.slug}</code>
          </h1>
          <p className="muted small">
            Request #{draft.id} · asked for by {draft.author} on {formatDate(draft.created_at)}
            {runHref && (
              <>
                {' · '}
                <a href={runHref} onClick={(event) => go(event, runHref)}>
                  run #{draft.run_id}
                </a>
              </>
            )}
          </p>
        </div>
        <div className="library-actions">
          <button type="button" className="secondary" onClick={copy}>
            {copied === 'yes' ? 'Copied' : 'Copy JSON'}
          </button>
          {copied === 'failed' && (
            <span className="small warning" role="status">
              Could not copy. Share this page's address instead.
            </span>
          )}
        </div>
      </div>

      {registered === true ? (
        <p className="banner banner-ok">
          A tool named <code>{draft.slug}</code> is registered now. Check it against this request before relying on it:
          the name matches, nothing else was compared.
        </p>
      ) : (
        <p className="banner banner-info">
          {registered === false && <strong>This tool does not exist yet. </strong>}
          {registered === 'unknown' && <strong>Could not check whether a tool of this name is registered. </strong>}
          The assistant wrote this specification because no registered tool did the job. A developer has to build and
          register it in code, through normal review; until then no workflow or skill can use the name. A model wrote
          it, so check it as you would any request.
        </p>
      )}

      <GraphBoundary resetKey={draft.id} fallback="This request isn't shaped as expected. Copy the JSON to read it.">
        <Spec document={draft.document} note={draft.note} />
      </GraphBoundary>
    </article>
  )
}

/** The specification itself. Rendered under a boundary: a row not written by `request_tool` may hold anything. */
function Spec({ document, note }: { document: unknown; note: string }) {
  const request = (typeof document === 'object' && document !== null ? document : {}) as ToolRequestDoc
  const considered = Array.isArray(request.considered) ? request.considered.filter((entry) => typeof entry === 'object' && entry !== null) : []
  const text = (value: unknown) => (typeof value === 'string' && value ? value : <span className="muted">Not stated</span>)
  return (
    <>
      <dl className="draft-approval-facts">
        <dt>Purpose</dt>
        <dd>{text(request.purpose)}</dd>
        <dt>Must reach</dt>
        <dd>{text(request.reaches)}</dd>
        <dt>Changes anything</dt>
        <dd>
          {typeof request.writes !== 'boolean' ? (
            <span className="muted">Not stated</span>
          ) : request.writes ? (
            'Yes: it writes outside the run (creates, updates or sends).'
          ) : (
            'No: it only reads.'
          )}
        </dd>
        {note && (
          <>
            <dt>Assistant's note</dt>
            <dd>{note}</dd>
          </>
        )}
      </dl>
      <div className="schema-columns">
        <section aria-labelledby="tool-request-input">
          <h2 id="tool-request-input">Input</h2>
          <SchemaFields schema={request.input_schema} />
        </section>
        <section aria-labelledby="tool-request-output">
          <h2 id="tool-request-output">Output</h2>
          <SchemaFields schema={request.output_schema} />
        </section>
      </div>
      <section aria-labelledby="tool-request-example">
        <h2 id="tool-request-example">Example</h2>
        <div className="schema-columns">
          <pre className="code-block" aria-label="Example input">
            {JSON.stringify(request.example?.input, null, 2)}
          </pre>
          <pre className="code-block" aria-label="Example output">
            {JSON.stringify(request.example?.output, null, 2)}
          </pre>
        </div>
      </section>
      <section aria-labelledby="tool-request-considered">
        <h2 id="tool-request-considered">Registered tools it considered</h2>
        {considered.length ? (
          <ul className="plain-list tool-request-considered">
            {considered.map((entry, index) => (
              <li key={index}>
                <code>{String(entry.tool ?? '')}</code> {String(entry.why_not ?? '')}
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">None listed.</p>
        )}
      </section>
    </>
  )
}
