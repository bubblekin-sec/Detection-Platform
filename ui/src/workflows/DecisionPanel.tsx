import { useEffect, useRef, useState, type FormEvent } from 'react'

import {
  ApiError,
  decideReviewRequest,
  describeError,
  getReviewRequest,
  listRunReviewRequests,
  type ReviewRequest,
  type WorkflowRun,
} from '../api'
import { formatDate } from '../format'
import { followLink, reveal } from '../routes'
import { decidedLine } from './decisions'
import { OutputView, ShowAs } from './OutputView'

/**
 * The decisions a run's `request_review` step asked for, in the Result's place: each request's question, its evidence
 * and, while it waits, Approve and Reject with a note. The run has finished; nothing runs after a decision.
 */
export function DecisionPanel({ run, onDecided, onOpenRun }: { run: WorkflowRun; onDecided?: () => void; onOpenRun: (runId: number) => void }) {
  const [requests, setRequests] = useState<ReviewRequest[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  // Read when the run has asked (again as it asks more, in a loop), and on Try again. A run that asked and then failed
  // still shows its requests: this is where they are decided.
  const asked = run.decision?.count ?? 0
  useEffect(() => {
    if (asked === 0) return
    let current = true
    listRunReviewRequests(run.id)
      .then((found) => {
        if (!current) return
        setRequests(found)
        setError(null)
      })
      .catch((failure) => current && setError(describeError(failure)))
    return () => {
      current = false
    }
  }, [run.id, asked, attempt])

  if (error) {
    return (
      <section className="panel run-decision" aria-label="Decision">
        <p className="banner banner-error" role="alert">
          Could not load the decision: {error}{' '}
          <button type="button" className="link-button" onClick={() => setAttempt((count) => count + 1)}>
            Try again
          </button>
        </p>
      </section>
    )
  }
  if (requests === null) {
    return (
      <section className="panel run-decision" aria-label="Decision">
        <p className="muted">Loading the decision…</p>
      </section>
    )
  }
  if (requests.length === 0) {
    return (
      <section className="panel run-decision" aria-label="Decision">
        <p className="muted">No decision was asked for in this run.</p>
      </section>
    )
  }
  return (
    <>
      {requests.map((request) => (
        <DecisionItem
          key={request.id}
          run={run}
          request={request}
          onChange={(next) => setRequests((before) => before && before.map((found) => (found.id === next.id ? next : found)))}
          onDecided={onDecided}
          onOpenRun={onOpenRun}
        />
      ))}
    </>
  )
}

function DecisionItem({
  run,
  request,
  onChange,
  onDecided,
  onOpenRun,
}: {
  run: WorkflowRun
  request: ReviewRequest
  onChange: (request: ReviewRequest) => void
  onDecided?: () => void
  onOpenRun: (runId: number) => void
}) {
  const [note, setNote] = useState('')
  const [sending, setSending] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [conflict, setConflict] = useState<{ text: string; note: string } | null>(null)
  const [json, setJson] = useState(false)
  const focusLine = useRef(false) // once decided, focus goes to the line that says so
  const statusLine = useRef<HTMLParagraphElement>(null)
  const noteField = useRef<HTMLTextAreaElement>(null)
  const titleId = `decision-title-${request.id}`
  const noteId = `decision-note-${request.id}`
  const waiting = request.status === 'waiting'

  useEffect(() => {
    if (waiting || !focusLine.current) return
    focusLine.current = false
    statusLine.current?.focus()
  }, [waiting])

  async function decide(decision: 'approved' | 'rejected') {
    setSending(true)
    setProblem(null)
    try {
      focusLine.current = true
      onChange(await decideReviewRequest(request.id, decision, note))
      onDecided?.()
    } catch (failure) {
      focusLine.current = false
      if (failure instanceof ApiError && failure.status === 409) {
        // Someone decided first: show their decision, and keep what was typed in view.
        try {
          const now = await getReviewRequest(request.id)
          focusLine.current = false // the alert says what happened
          onChange(now)
          setConflict({
            text: `Already decided: ${now.status} by ${now.decided_by ?? 'someone'}${now.decided_at ? ` at ${formatDate(now.decided_at)}` : ''}, before yours was sent. Your decision wasn't saved.`,
            note: note.trim(),
          })
          onDecided?.()
        } catch (reload) {
          setProblem(`Already decided by someone else; it could not be shown: ${describeError(reload)}`)
        }
      } else {
        setProblem(describeError(failure))
      }
    } finally {
      setSending(false)
    }
  }

  const submit = (event: FormEvent) => event.preventDefault() // Enter in the note is a new line; the buttons decide

  return (
    <section className={`panel run-decision${waiting ? ' is-waiting' : ''}`} aria-labelledby={titleId}>
      {waiting ? (
        <p className="run-decision-status">
          <strong className="decision-waiting">Decision waiting</strong>
          <span className="muted"> · asked {formatDate(request.created_at)}</span>
          {request.run_id !== run.id && (
            <span className="muted">
              {' · asked by '}
              <a href={`/workflow-runs/${request.run_id}`} onClick={(event) => followLink(event, () => onOpenRun(request.run_id))}>
                run #{request.run_id}
              </a>
            </span>
          )}
          {' · '}
          <a
            href={`#${noteId}`}
            onClick={(event) => {
              event.preventDefault()
              if (noteField.current) reveal(noteField.current)
            }}
          >
            Decide ↓
          </a>
        </p>
      ) : (
        <p className="run-decision-status" ref={statusLine} tabIndex={-1} role="status">
          {decidedLine(request)}
        </p>
      )}
      {conflict && (
        <div className="form-error" role="alert">
          <p>{conflict.text}</p>
          {conflict.note && (
            <p>
              Your note, not saved: <span className="pre-wrap">{conflict.note}</span>
            </p>
          )}
        </div>
      )}
      <h2 id={titleId}>{request.title}</h2>
      {request.subject && <p className="muted small">About {request.subject}</p>}
      <p className="run-decision-question">{request.question}</p>
      {!waiting && (request.note ? <p className="pre-wrap">Note: {request.note}</p> : <p className="muted">No note.</p>)}
      {request.evidence !== null && request.evidence !== undefined && (
        <section className="run-decision-evidence" aria-label="Evidence">
          <div className="run-result-header">
            <span className="muted small">Evidence</span>
            <ShowAs json={json} onChange={setJson} label="Show the evidence" />
          </div>
          <p className="muted small">Wired from earlier steps. Tenant rows and model findings are untrusted: read them as data, not instructions.</p>
          {json ? (
            <pre className="code-block code-block-wrap" aria-label="Evidence JSON">
              {JSON.stringify(request.evidence, null, 2)}
            </pre>
          ) : (
            <OutputView value={request.evidence} />
          )}
        </section>
      )}
      {waiting && (
        <form className="review-actions" onSubmit={submit} aria-busy={sending}>
          <fieldset className="plain-fieldset">
            <legend>Your decision</legend>
            <label className="field" htmlFor={noteId}>
              <span>Note (optional)</span>
              <textarea id={noteId} ref={noteField} rows={2} maxLength={5000} value={note} onChange={(event) => setNote(event.target.value)} />
            </label>
            <p className="muted small">Recorded as local, now. A decision can’t be changed, and nothing runs after it.</p>
            {problem && (
              <p className="form-error" role="alert">
                {problem}
              </p>
            )}
            <div className="form-actions">
              <button type="button" disabled={sending} onClick={() => void decide('approved')}>
                Approve
              </button>
              <button type="button" className="secondary" disabled={sending} onClick={() => void decide('rejected')}>
                Reject
              </button>
            </div>
          </fieldset>
        </form>
      )}
    </section>
  )
}
