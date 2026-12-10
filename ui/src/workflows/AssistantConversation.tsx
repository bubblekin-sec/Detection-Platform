import { useId, type FormEvent, type KeyboardEvent, type MouseEvent, type ReactNode, type RefObject } from 'react'

import type { Draft } from '../api'
import { formatNumber, plural } from '../format'
import { dataQueryHref, definitionHref, followLink, huntingQueryHref } from '../routes'
import { NoWorker, WorkerBanners } from '../RunSections'
import { AgentCalls } from './AgentCalls'
import { draftHref } from './drafts'
import { RunProposal } from './RunProposal'
import { HISTORY_TURNS, MAX_MESSAGE, type Assistant, type Reply } from './useAssistant'
import type { useWorkflowRun } from './useWorkflowRun'

/** What the editor's panel draws for a reply itself, and the drafts that covers (they get no row). */
export interface DrawnHere {
  drafts: number[]
  card: ReactNode
}

const COUNT_FROM = 3600 // show the character count once a message gets near the limit

/**
 * The messages so far, each reply with what it drafted, filed or proposed. `proposal` draws what a reply changes in the
 * editor the conversation sits beside, in place of those drafts' rows.
 */
export function Transcript({
  assistant,
  onNavigate,
  proposal,
}: {
  assistant: Assistant
  onNavigate: (href: string) => void
  proposal?: (index: number, reply: Reply) => DrawnHere | null
}) {
  const { entries, awaiting, state, sending, workerDown, sendAgain } = assistant
  return (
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
                  awaiting={index === entries.length - 1 && awaiting}
                  onNavigate={onNavigate}
                  onSendAgain={index === entries.length - 1 ? sendAgain : null}
                  busy={sending}
                  workerDown={workerDown}
                  proposal={proposal?.(index, entry) ?? null}
                />
              ) : (
                <Progress state={state} runId={entry.runId} />
              )}
            </div>
          </li>
        ),
      )}
    </ol>
  )
}

/** The message box, with what stops or delays a message above it. */
export function Composer({
  assistant,
  inputRef,
  rows = 4,
}: {
  assistant: Assistant
  inputRef: RefObject<HTMLTextAreaElement | null>
  rows?: number
}) {
  const { message, setMessage, sending, waiting, awaiting, error, state, workerDown, usage, entries, send } = assistant
  const id = useId()
  const tooLong = message.length > MAX_MESSAGE
  const said = entries.filter((entry) => entry.role === 'user' || entry.reply).length

  function submit(event: FormEvent) {
    event.preventDefault()
    void send(message.trim())
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
      event.preventDefault()
      if (!tooLong) void send(message.trim())
    }
  }

  return (
    <>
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
          <label htmlFor={id}>Message</label>
          <textarea
            id={id}
            ref={inputRef}
            className="prose-input"
            rows={rows}
            value={message}
            onChange={(event) => setMessage(event.target.value)}
            onKeyDown={onKeyDown}
            aria-invalid={tooLong || undefined}
            aria-describedby={awaiting ? `assistant-awaiting ${id}-hint` : `${id}-hint`}
          />
          <p id={`${id}-hint`} className="small muted">
            {message.length > COUNT_FROM && (
              <span className={tooLong ? 'field-error' : undefined}>
                {formatNumber(message.length)} / {formatNumber(MAX_MESSAGE)}
                {tooLong ? ': too long to send. ' : '. '}
              </span>
            )}
            Each message is one model run and uses tokens. Ctrl+Enter sends.
            {usage && usage.limit > 0 && ` ${usage.left} of ${usage.limit} messages left today.`}
            {said > HISTORY_TURNS && ` The assistant sees your last ${HISTORY_TURNS} messages.`}
          </p>
        </div>
        <button type="submit" disabled={sending || waiting || !message.trim() || tooLong}>
          {sending ? 'Sending…' : 'Send'}
        </button>
      </form>
    </>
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
      Writing a reply (usually 10 seconds to 3 minutes)…{' '}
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
  proposal,
}: {
  entry: Reply
  awaiting: boolean
  onNavigate: (href: string) => void
  onSendAgain: (() => void) | null
  busy: boolean
  workerDown: boolean
  proposal: DrawnHere | null
}) {
  const go = (event: MouseEvent<HTMLAnchorElement>, href: string) => followLink(event, () => onNavigate(href))
  const runHref = `/workflow-runs/${entry.runId}`
  const calls = entry.trace?.calls ?? []
  const problems = calls.filter((call) => call.status !== 'ok').length
  // A tool request is stored beside the drafts but is not one: nothing to save, a developer builds it. Nor is a
  // proposed run: nothing to save, a person starts it here.
  const proposals = entry.drafts.filter((draft) => draft.kind === 'run_request')
  const saved = entry.drafts.filter((draft) => draft.kind !== 'run_request' && !proposal?.drafts.includes(draft.id))
  const requests = saved.filter((draft) => draft.kind === 'tool_request').length
  const definitions = saved.length - requests
  return (
    <>
      {awaiting && (
        <p id="assistant-awaiting" className="assistant-awaiting small">
          <strong>Needs your answer</strong>{' '}
          <span className="muted">
            {definitions === 0 && proposals.length === 0 && !proposal && 'No draft yet. '}Answer in the message box; your answer is sent with this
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
      {proposal?.card}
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
