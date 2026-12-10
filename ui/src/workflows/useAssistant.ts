import { useEffect, useRef, useState } from 'react'

import {
  ApiError,
  describeError,
  getAssistantUsage,
  getWorkerStatus,
  listRunDrafts,
  sendAssistantMessage,
  type AgentTrace,
  type AssistantEditing,
  type AssistantTurn,
  type Draft,
  type WorkflowRun,
  type WorkflowRunStatus,
} from '../api'
import { duration, isRunActive } from './coverage'
import { useWorkflowRun } from './useWorkflowRun'

export const MAX_MESSAGE = 4000
export const HISTORY_TURNS = 10 // the API takes at most 10 earlier messages

export interface Reply {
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
  applied?: number[] // its drafts that were applied in the editor and saved
}

/** One message in the transcript. A reply is a worker run until it finishes. `base`: the document that was open in the
 * editor when the message was sent from there. */
export type Entry = { role: 'user'; text: string; base?: string } | Reply

/** A transcript survives leaving the page and coming back, until the tab closes or New conversation. */
function loadEntries(storageKey: string | null): Entry[] {
  if (storageKey === null) return []
  try {
    const stored: unknown = JSON.parse(sessionStorage.getItem(storageKey) ?? '[]')
    return Array.isArray(stored) ? (stored as Entry[]) : []
  } catch {
    return []
  }
}

export function storeEntries(storageKey: string, entries: Entry[]) {
  try {
    sessionStorage.setItem(storageKey, JSON.stringify(entries))
  } catch {
    // storage full or unavailable: the conversation still works, it just won't survive leaving the page
  }
}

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
 * A conversation with the library assistant: the transcript, the message being written, and the reply on its way. Each
 * message is a worker run of the seeded `assistant` workflow; one reply at a time. Used by its own page and by the
 * workflow editor's panel, which sends the open workflow along (`editing`, read when a message is sent).
 */
export function useAssistant({
  storageKey,
  pollMs,
  editing,
  onReply,
  enabled = true,
}: {
  storageKey: string | null // null: kept only while the component is mounted
  pollMs?: number
  editing?: () => { base: string; sent: AssistantEditing | undefined }
  onReply?: (reply: Reply) => void
  enabled?: boolean // false until the conversation is shown: whether a worker is running isn't asked before
}) {
  const [entries, setEntries] = useState<Entry[]>(() => loadEntries(storageKey))
  const [message, setMessage] = useState('')
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [workerDown, setWorkerDown] = useState(false)
  const [usage, setUsage] = useState<{ limit: number; left: number } | null>(null) // today's messages; null: not known
  const pending = entries.find((entry): entry is Reply => entry.role === 'assistant' && !entry.done)
  const pendingId = pending?.runId ?? null
  const state = useWorkflowRun(pendingId, pollMs)
  const replied = useRef(onReply)
  useEffect(() => {
    replied.current = onReply
  })

  useEffect(() => {
    if (storageKey !== null) storeEntries(storageKey, entries)
  }, [storageKey, entries])

  // Drafts change after a reply (a person saves one as a version): refresh what each row says once, on arrival, and when
  // told that one was saved (`refreshDrafts`).
  const [refreshes, setRefreshes] = useState(0)
  const shown = useRef(entries)
  useEffect(() => {
    shown.current = entries
  })
  useEffect(() => {
    let current = true
    const runs = shown.current.flatMap((entry) => (entry.role === 'assistant' && entry.done && entry.drafts.length > 0 ? [entry.runId] : []))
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
  }, [refreshes])

  // Before sending: say so when no worker would pick a message up (sending is still allowed; it waits).
  useEffect(() => {
    if (!enabled) return
    let current = true
    getWorkerStatus()
      .then((status) => current && setWorkerDown(!status.alive))
      .catch(() => {})
    return () => {
      current = false
    }
  }, [enabled])

  // Asked again after each message, so it counts those sent elsewhere too.
  const messages = entries.length
  useEffect(() => {
    if (!enabled) return
    let current = true
    getAssistantUsage()
      .then((found) => current && setUsage(found))
      .catch(() => {}) // an extra: sending says when they are used up
    return () => {
      current = false
    }
  }, [enabled, messages])

  // When the pending run finishes, record its reply (or why there is none) and the drafts it saved, whatever its status.
  const run = state.run
  useEffect(() => {
    if (!run || run.id !== pendingId || isRunActive(run)) return
    let current = true
    listRunDrafts(run.id)
      .catch(() => [] as Draft[])
      .then((drafts) => {
        if (!current) return
        const reply = finished(run, drafts)
        setEntries((all) => all.map((entry) => (entry.role === 'assistant' && entry.runId === run.id ? reply : entry)))
        replied.current?.(reply)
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
      const open = editing?.()
      const run = await sendAssistantMessage(text, history(entries), open?.sent)
      setEntries((all) => [...all, { role: 'user', text, ...(open && { base: open.base }) }, queued(run)])
      if (!retry) setMessage('')
    } catch (failure) {
      setError(failure instanceof ApiError ? describeError(failure) : `Not sent: ${describeError(failure)}`)
    } finally {
      setSending(false)
    }
  }

  function startOver() {
    const question = pendingId !== null ? 'A reply is still on its way. Start a new conversation anyway?' : 'Start a new conversation? This one is cleared, and drafts it saved can no longer be opened from here.'
    if (!window.confirm(question)) return false
    setEntries([])
    setError(null)
    return true
  }

  const last = entries.at(-1)
  const lastQuestion = entries.at(-2)
  return {
    entries,
    message,
    setMessage,
    sending,
    error,
    workerDown,
    usage,
    state,
    waiting: pendingId !== null,
    awaiting: last?.role === 'assistant' && last.done && last.needsAnswer === true, // a question nobody has answered
    send,
    /** Sends the failed last message again; null when the last reply didn't fail. */
    sendAgain:
      last?.role === 'assistant' && last.done && !last.reply && lastQuestion?.role === 'user'
        ? () => void send(lastQuestion.text, true)
        : null,
    startOver,
    refreshDrafts: () => setRefreshes((n) => n + 1),
  }
}

export type Assistant = ReturnType<typeof useAssistant>
