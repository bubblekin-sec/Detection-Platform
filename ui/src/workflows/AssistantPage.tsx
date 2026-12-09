import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type MouseEvent } from 'react'

import {
  ApiError,
  describeError,
  getWorkerStatus,
  listRunDrafts,
  sendAssistantMessage,
  type AgentTrace,
  type AssistantTurn,
  type Draft,
  type WorkflowRun,
  type WorkflowRunStatus,
} from '../api'
import { formatNumber, plural } from '../format'
import { dataQueryHref, definitionHref, followLink, huntingQueryHref } from '../routes'
import { NoWorker, WorkerBanners } from '../RunSections'
import { AgentCalls } from './AgentCalls'
import { draftHref } from './drafts'
import { RunProposal } from './RunProposal'
import { duration, isRunActive } from './coverage'
import { useWorkflowRun } from './useWorkflowRun'

const STORAGE_KEY = 'library-assistant'
const MAX_MESSAGE = 4000
const COUNT_FROM = 3600 // show the character count once a message gets near the limit
const HISTORY_TURNS = 10 // the API takes at most 10 earlier messages
const EXAMPLE =
  'A workflow that reads an article and lists the ATT&CK techniques it describes, using the extract-behaviours skill.'

interface Reply {
  role: 'assistant'
  runId: number
  done: boolean
  status: WorkflowRunStatus
  reply: string | null // the agent's answer, when it gave one
  needsAnswer?: boolean // the reply is a question, which the next message answers
  failure: string | null // why there is none
  tokens: number
  budget: number
  took: string | null
  trace: AgentTrace | null
  drafts: Draft[]
}

/** One message in the transcript. A reply is a worker run until it finishes. */
type Entry = { role: 'user'; text: string } | Reply

/** The transcript survives opening a draft in the editor and coming back, until the tab closes or New conversation. */
function loadEntries(): Entry[] {
  try {
    const stored: unknown = JSON.parse(sessionStorage.getItem(STORAGE_KEY) ?? '[]')
    return Array.isArray(stored) ? (stored as Entry[]) : []
  } catch {
    return []
  }
}

/** Where a draft opens: a tool request's own page, the editor of the saved definition or query it changes, or a new one. */

/** The earlier messages the model sees, oldest first: exchanges that got a reply, never failed or cancelled ones. */
function history(entries: Entry[]): AssistantTurn[] {
  const turns: AssistantTurn[] = []
  entries.forEach((entry, index) => {
    const answer = entries[index + 1]
    if (entry.role === 'user' && answer?.role === 'assistant' && answer.reply) {
      turns.push({ role: 'user', text: entry.text.slice(0, MAX_MESSAGE) }, { role: 'assistant', text: answer.reply.slice(0, MAX_MESSAGE) })
    }
  })
  return turns.slice(-HISTORY_TURNS)
}

/** A run saved the same definition twice when the assistant revised it: the last one is the draft. Each proposed
 * run stands on its own (one workflow on two articles is two proposals). */
function latestDrafts(drafts: Draft[]): Draft[] {
  const key = (draft: Draft) => (draft.kind === 'run_request' ? `run/${draft.id}` : `${draft.kind}/${draft.slug}`)
  const last = new Map(drafts.map((draft) => [key(draft), draft]))
  return drafts.filter((draft) => last.get(key(draft)) === draft)
}

function finished(run: WorkflowRun, drafts: Draft[]): Reply {
  const step = run.steps[0]
  const output = step?.output as { reply?: unknown; needs_answer?: unknown } | null | undefined
  const reply = typeof output?.reply === 'string' && output.reply ? output.reply : null
  const failure = reply
    ? null
    : run.status === 'cancelled'
      ? 'Cancelled. No reply.'
      : `No reply: ${run.error ?? step?.error ?? 'the run ended without one.'}`
  return {
    role: 'assistant',
    runId: run.id,
    done: true,
    status: run.status,
    reply,
    needsAnswer: reply !== null && output?.needs_answer === true,
    failure,
    tokens: run.tokens_used,
    budget: run.token_budget,
    took: duration(run.started_at, run.finished_at),
    // Kept without each call's output (whole documents and tool lists), which the transcript never shows.
    trace: step?.trace ? { ...step.trace, calls: step.trace.calls.map(({ output: _output, ...call }) => call) } : null,
    drafts: latestDrafts(drafts),
  }
}

function queued(run: WorkflowRun): Reply {
  return {
    role: 'assistant', runId: run.id, done: false, status: run.status, reply: null, failure: null, tokens: 0,
    budget: run.token_budget, took: null, trace: null, drafts: [],
  }
}

/**
 * The library assistant (`/library/assistant`): a conversation that writes workflow and skill definitions. Each
 * message is a worker run of the seeded `assistant` workflow; what it writes arrives as drafts, which open in the
 * editor and become versions only when a person saves them there. It cannot run anything. One reply at a time.
 */
export function AssistantPage({ onNavigate, pollMs }: { onNavigate: (href: string) => void; pollMs?: number }) {
  const [entries, setEntries] = useState<Entry[]>(loadEntries)
  const [message, setMessage] = useState('')
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [workerDown, setWorkerDown] = useState(false)
  const pending = entries.find((entry): entry is Reply => entry.role === 'assistant' && !entry.done)
  const pendingId = pending?.runId ?? null
  const state = useWorkflowRun(pendingId, pollMs)
  const input = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    try {
      sessionStorage.setItem(STORAGE_KEY, JSON.stringify(entries))
    } catch {
      // storage full or unavailable: the conversation still works, it just won't survive leaving the page
    }
  }, [entries])

  // Drafts change after a reply (a person saves one as a version): refresh what each row says once, on arrival.
  useEffect(() => {
    let current = true
    const runs = loadEntries().flatMap((entry) => (entry.role === 'assistant' && entry.done && entry.drafts.length > 0 ? [entry.runId] : []))
    for (const runId of runs) {
      listRunDrafts(runId)
        .then((drafts) => {
          if (!current) return
          setEntries((all) =>
            all.map((entry) => (entry.role === 'assistant' && entry.runId === runId ? { ...entry, drafts: latestDrafts(drafts) } : entry)),
          )
        })
        .catch(() => {}) // keep what was stored
    }
    return () => {
      current = false
    }
  }, [])

  // Before sending: say so when no worker would pick a message up (sending is still allowed; it waits).
  useEffect(() => {
    let current = true
    getWorkerStatus()
      .then((status) => current && setWorkerDown(!status.alive))
      .catch(() => {})
    return () => {
      current = false
    }
  }, [])

  // When the pending run finishes, record its reply (or why there is none) and the drafts it saved, whatever its status.
  const run = state.run
  useEffect(() => {
    if (!run || run.id !== pendingId || isRunActive(run)) return
    let current = true
    listRunDrafts(run.id)
      .catch(() => [] as Draft[])
      .then((drafts) => {
        if (!current) return
        setEntries((all) => all.map((entry) => (entry.role === 'assistant' && entry.runId === run.id ? finished(run, drafts) : entry)))
        input.current?.focus()
      })
    return () => {
      current = false
    }
  }, [run, pendingId])

  /** Send `text` with the conversation so far. `retry` sends a failed exchange's message again as a new exchange; the
   * failed one stays, with any drafts it saved, and is never part of the history the model sees. */
  async function send(text: string, retry = false) {
    if (!text || sending || pendingId !== null) return
    setError(null)
    setSending(true)
    try {
      const run = await sendAssistantMessage(text, history(entries))
      setEntries((all) => [...all, { role: 'user', text }, queued(run)])
      if (!retry) setMessage('')
    } catch (failure) {
      setError(failure instanceof ApiError ? describeError(failure) : `Not sent: ${describeError(failure)}`)
    } finally {
      setSending(false)
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    void send(message.trim())
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
      event.preventDefault()
      void send(message.trim())
    }
  }

  function startOver() {
    const question = pendingId !== null ? 'A reply is still on its way. Start a new conversation anyway?' : 'Start a new conversation? This one is cleared, and drafts it saved can no longer be opened from here.'
    if (!window.confirm(question)) return
    setEntries([])
    setError(null)
  }

  const go = (event: MouseEvent<HTMLAnchorElement>, href: string) => followLink(event, () => onNavigate(href))
  const waiting = pendingId !== null
  const tooLong = message.length > MAX_MESSAGE
  const said = entries.filter((entry) => entry.role === 'user' || entry.reply).length
  const last = entries.at(-1)
  const lastQuestion = entries.at(-2)
  const awaiting = last?.role === 'assistant' && last.done && last.needsAnswer === true // a question nobody has answered

  return (
    <section className="page assistant-page">
      <div className="page-header page-header-row">
        <div>
          <a className="back-link" href="/library" onClick={(event) => go(event, '/library')}>
            ← Library
          </a>
          <h1>Library assistant</h1>
          <p className="muted">
            Describe a workflow or skill, or ask it to run a saved workflow. The assistant reads the library, asks when
            a request is unclear and saves validated drafts; a run it proposes waits for you to click Start run here,
            and then shows under Runs. Nothing runs or becomes a version until you do, or until you save a draft.
          </p>
        </div>
        {entries.length > 0 && (
          <div className="library-actions">
            <button type="button" className="secondary" onClick={startOver}>
              New conversation
            </button>
          </div>
        )}
      </div>

      {entries.length === 0 ? (
        <div className="assistant-empty muted">
          <p>
            It can list the tools and saved definitions, start from an existing one, check a document as saving would,
            and save drafts. A workflow can only use saved skills, so a new skill is drafted and saved first. When a
            workflow needs a tool nobody has built, it files a request for a developer instead. Asked to run a saved
            workflow (“run soc-briefing on article 23”), it proposes the run for you to start; workflows that query a
            security platform's tenant are started from their own page.
          </p>
          <p>
            For example: “{EXAMPLE}”{' '}
            <button type="button" className="link-button" onClick={() => setMessage(EXAMPLE)}>
              Use this example
            </button>
          </p>
        </div>
      ) : (
        <ol className="assistant-transcript" aria-label="Conversation">
          {entries.map((entry, index) =>
            entry.role === 'user' ? (
              <li key={index} className="assistant-turn">
                <p className="assistant-role muted small">You</p>
                <p className="assistant-text assistant-question">{entry.text}</p>
              </li>
            ) : (
              <li key={index} className="assistant-turn">
                <p className="assistant-role muted small">Assistant</p>
                <div className="panel assistant-reply">
                  {entry.done ? (
                    <ReplyBody
                      entry={entry}
                      awaiting={entry === last && awaiting}
                      onNavigate={onNavigate}
                      onSendAgain={
                        entry === last && !entry.reply && lastQuestion?.role === 'user'
                          ? () => void send(lastQuestion.text, true)
                          : null
                      }
                      busy={sending}
                      workerDown={workerDown}
                    />
                  ) : (
                    <Progress state={state} runId={entry.runId} />
                  )}
                </div>
              </li>
            ),
          )}
        </ol>
      )}

      {error && (
        <p className="banner banner-error" role="alert">
          {error}
        </p>
      )}
      {state.error && (
        <p className="banner banner-error" role="alert">
          {state.error}
        </p>
      )}
      {workerDown && !waiting && (
        <NoWorker>
          <strong>No worker is running</strong>: a message waits until one starts.
        </NoWorker>
      )}
      <form className="assistant-form" onSubmit={submit}>
        <div className="field">
          <label htmlFor="assistant-message">Message</label>
          <textarea
            id="assistant-message"
            ref={input}
            className="prose-input"
            rows={4}
            value={message}
            onChange={(event) => setMessage(event.target.value)}
            onKeyDown={onKeyDown}
            aria-invalid={tooLong || undefined}
            aria-describedby={awaiting ? 'assistant-awaiting assistant-message-hint' : 'assistant-message-hint'}
          />
          <p id="assistant-message-hint" className="small muted">
            {message.length > COUNT_FROM && (
              <span className={tooLong ? 'field-error' : undefined}>
                {formatNumber(message.length)} / {formatNumber(MAX_MESSAGE)}
                {tooLong ? ': too long to send. ' : '. '}
              </span>
            )}
            Each message is one model run and uses tokens. Ctrl+Enter sends.
            {said > HISTORY_TURNS && ` The assistant sees your last ${HISTORY_TURNS} messages.`}
          </p>
        </div>
        <button type="submit" disabled={sending || waiting || !message.trim() || tooLong}>
          {sending ? 'Sending…' : 'Send'}
        </button>
      </form>
    </section>
  )
}

/** A reply on its way: waiting for a worker, or being written. */
function Progress({ state, runId }: { state: ReturnType<typeof useWorkflowRun>; runId: number }) {
  const { run, worker, workerGone, busy, cancel } = state
  if (!run || run.id !== runId) return <p className="muted" role="status">Waiting for the run…</p>
  if (run.status === 'queued' || workerGone) {
    return (
      <WorkerBanners
        status={run.status}
        step="its reply"
        worker={worker}
        workerGone={workerGone}
        cancelling={busy || run.cancel_requested}
        onCancel={cancel}
        afterCancel="send the message again"
      />
    )
  }
  if (run.cancel_requested) return <p className="muted" role="status">Cancelling after the current turn…</p>
  return (
    <p className="muted" role="status">
      Writing a reply (usually 10 to 60 seconds)…{' '}
      <button type="button" className="link-button" onClick={cancel} disabled={busy}>
        Cancel
      </button>
    </p>
  )
}

function ReplyBody({
  entry,
  awaiting,
  onNavigate,
  onSendAgain,
  busy,
  workerDown,
}: {
  entry: Reply
  awaiting: boolean
  onNavigate: (href: string) => void
  onSendAgain: (() => void) | null
  busy: boolean
  workerDown: boolean
}) {
  const go = (event: MouseEvent<HTMLAnchorElement>, href: string) => followLink(event, () => onNavigate(href))
  const runHref = `/workflow-runs/${entry.runId}`
  const calls = entry.trace?.calls ?? []
  const problems = calls.filter((call) => call.status !== 'ok').length
  // A tool request is stored beside the drafts but is not one: nothing to save, a developer builds it. Nor is a
  // proposed run: nothing to save, a person starts it here.
  const proposals = entry.drafts.filter((draft) => draft.kind === 'run_request')
  const saved = entry.drafts.filter((draft) => draft.kind !== 'run_request')
  const requests = saved.filter((draft) => draft.kind === 'tool_request').length
  const definitions = saved.length - requests
  return (
    <>
      {awaiting && (
        <p id="assistant-awaiting" className="assistant-awaiting small">
          <strong>Needs your answer</strong>{' '}
          <span className="muted">
            {definitions === 0 && proposals.length === 0 && 'No draft yet. '}Answer in the message box; your answer is sent with this
            question.
          </span>
        </p>
      )}
      {entry.reply && <p className="assistant-text">{entry.reply}</p>}
      {entry.failure && (
        <p className={entry.status === 'cancelled' ? 'muted' : 'banner banner-error'} role={entry.status === 'cancelled' ? undefined : 'alert'}>
          {entry.failure}
        </p>
      )}
      {proposals.length > 0 && (
        <section className="assistant-drafts" aria-label="Proposed runs">
          <h3 className="small">
            {entry.reply
              ? `Proposed ${proposals.length === 1 ? 'run' : `runs (${proposals.length})`}: nothing runs until you start it`
              : `It proposed ${plural(proposals.length, 'run')} before it stopped: check each before you start it`}
          </h3>
          <ul className="plain-list">
            {proposals.map((draft) => (
              <RunProposal key={draft.id} draft={draft} go={go} workerDown={workerDown} />
            ))}
          </ul>
        </section>
      )}
      {saved.length > 0 && (
        <section className="assistant-drafts" aria-label={definitions === 0 ? 'Tool requests' : 'Drafts'}>
          <h3 className="small">
            {entry.reply
              ? [definitions > 0 && `Drafts saved (${definitions})`, requests > 0 && `Tool requests filed (${requests})`]
                  .filter(Boolean)
                  .join(' · ')
              : `It ${[definitions > 0 && `saved ${plural(definitions, 'draft')}`, requests > 0 && `filed ${plural(requests, 'tool request')}`]
                  .filter(Boolean)
                  .join(' and ')} before it stopped`}
          </h3>
          <ul className="plain-list">
            {saved.map((draft) => (
              <DraftRow key={draft.id} draft={draft} go={go} />
            ))}
          </ul>
        </section>
      )}
      <p className="muted small assistant-receipt">
        <a href={runHref} onClick={(event) => go(event, runHref)}>
          run #{entry.runId}
        </a>
        {entry.took && ` · ${entry.took}`} · {formatNumber(entry.tokens)} of {formatNumber(entry.budget)} tokens
        {onSendAgain && (
          <>
            {' · '}
            <button type="button" className="link-button" onClick={onSendAgain} disabled={busy}>
              Send again
            </button>{' '}
            (another run)
          </>
        )}
      </p>
      {entry.trace && (
        <details>
          <summary className="small">
            {plural(calls.length, 'tool call')}
            {problems > 0 && `, ${problems} not ok`}
          </summary>
          <AgentCalls trace={entry.trace} label="The assistant's tool calls" />
        </details>
      )}
    </>
  )
}

const DRAFT_KIND_TEXT: Record<Exclude<Draft['kind'], 'tool_request' | 'run_request'>, string> = {
  workflow: 'Workflow',
  skill: 'Skill',
  data_query: 'Data query',
  hunting_query: 'Hunting query',
}

function DraftRow({ draft, go }: { draft: Draft; go: (event: MouseEvent<HTMLAnchorElement>, href: string) => void }) {
  const href = draftHref(draft)
  if (draft.kind === 'run_request') return null // never passed here (listed as a proposed run); narrows the kind
  if (draft.kind === 'tool_request') {
    return (
      <li className="draft-row">
        <div>
          <p>
            <span className="muted">Tool request</span> <code>{draft.slug}</code> · <span>For a developer to build; nothing can use it yet</span>
          </p>
          {draft.note && <p className="muted small">{draft.note}</p>}
        </div>
        <a className="button" href={href} onClick={(event) => go(event, href)}>
          Open request
        </a>
      </li>
    )
  }
  const base = draft.base_version
  const latest = draft.latest_version
  let status
  if (latest === null) status = <span>New: saving makes version 1</span>
  else if (base !== null && base < latest)
    status = (
      <span className="warning">
        Made from v{base}; v{latest} saved since
      </span>
    )
  else if (base === null) status = <span className="warning">New when drafted; v{latest} saved since</span>
  else {
    const versionHref =
      draft.kind === 'data_query'
        ? dataQueryHref(draft.slug, { version: base })
        : draft.kind === 'hunting_query'
          ? huntingQueryHref(draft.slug, { version: base })
          : definitionHref(draft.kind, draft.slug, { version: base })
    status = (
      <span>
        Edits{' '}
        <a href={versionHref} onClick={(event) => go(event, versionHref)}>
          v{base}
        </a>
      </span>
    )
  }
  return (
    <li className="draft-row">
      <div>
        <p>
          <span className="muted">{DRAFT_KIND_TEXT[draft.kind]}</span>{' '}
          {draft.kind === 'data_query' || draft.kind === 'hunting_query' ? (
            <code>{draft.slug}</code>
          ) : (
            <>
              <strong>{draft.name}</strong> <code className="muted">{draft.slug}</code>
            </>
          )}{' '}
          · {status}
        </p>
        {draft.note && <p className="muted small">{draft.note}</p>}
      </div>
      <a className="button" href={href} onClick={(event) => go(event, href)}>
        Open in editor
      </a>
    </li>
  )
}
