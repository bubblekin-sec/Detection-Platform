import { useEffect, useRef, useState } from 'react'

import {
  ApiError,
  checkDataQuery,
  describeError,
  getDataQuery,
  getDraft,
  listDataQueryVersions,
  saveDataQuery,
  type DataQueryExplanation,
  type Draft,
} from '../api'
import { dataQueryHref, setLeaveGuard } from '../routes'
import { splitError, type Notice } from './definitions'
import { EditChanges } from './DocumentChanges'
import { DraftBanner } from './DraftBanner'
import { lineColumn, locate, scanJson, selectLine } from './jsonLocate'
import { QueryExplanation } from './QueryExplanation'

const TEMPLATE = {
  name: 'new_query',
  description: 'Articles fetched in the last `hours` hours, by source.',
  dataset: 'articles',
  input_schema: { type: 'object', required: ['hours'], properties: { hours: { type: 'integer', minimum: 1, maximum: 720 } } },
  where: [{ field: 'fetched_at', op: 'within_hours', value: '$input.hours' }],
  group_by: ['source'],
  aggregates: [{ name: 'articles', fn: 'count' }],
  order_by: [{ field: 'articles', desc: true }],
  limit: 50,
}
const CHECK_DELAY_MS = 400

interface Loaded {
  text: string // the saved text the edit starts from ('' for a new query); a draft's text differs from it
  shown: string // what the editor opens with: that text, the template, or the draft
  from: number | null // the version the edit started from; null for a new query
  latest: number | null
  draft?: Draft
}

async function loadBase(name: string | null, from: number | null): Promise<Loaded> {
  if (name === null) return { text: '', shown: JSON.stringify(TEMPLATE, null, 2), from: null, latest: null }
  const [found, versions] = await Promise.all([getDataQuery(name, from ?? undefined), listDataQueryVersions(name)])
  const text = JSON.stringify(found.document, null, 2)
  return { text, shown: text, from: found.version, latest: versions[0]?.version ?? found.version }
}

function asObject(text: string): Record<string, unknown> | null {
  try {
    const value: unknown = JSON.parse(text)
    return typeof value === 'object' && value !== null && !Array.isArray(value) ? (value as Record<string, unknown>) : null
  } catch {
    return null
  }
}

/** An assistant draft over the latest version of its query (or none, for a new one). */
async function loadDraft(name: string | null, id: number): Promise<Loaded> {
  const draft = await getDraft(id)
  if (draft.kind !== 'data_query' || (name !== null && draft.slug !== name)) {
    throw new Error(`draft #${id} is the ${draft.kind.replace('_', ' ')} '${draft.slug}', not this data query.`)
  }
  if (name === null && draft.latest_version !== null) return { text: '', shown: '', from: null, latest: null, draft }
  return { ...(await loadBase(name, null)), shown: JSON.stringify(draft.document, null, 2), draft }
}

interface Problem {
  path: string | null
  message: string
  offset?: number // a syntax error's position
}

/** A check of the editor's text: what saving would approve, or why it would be refused. */
type Check =
  | { state: 'checking' }
  | { state: 'ok'; explanation: DataQueryExplanation }
  | { state: 'invalid'; problems: Problem[] }
  | { state: 'failed'; reason: string }

/** The document and the name it is saved under, or the problems that stop it being sent. */
function prepare(text: string, name: string | null): { document: Record<string, unknown>; target: string } | Problem[] {
  const scan = scanJson(text)
  if (scan.error) return [{ path: null, message: `Not valid JSON: ${scan.error.message}.`, offset: scan.error.offset }]
  const parsed: unknown = JSON.parse(text)
  if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
    return [{ path: null, message: 'The document must be a JSON object ({ … }).' }]
  }
  const document = parsed as Record<string, unknown>
  const target = name ?? (typeof document.name === 'string' ? document.name : '')
  if (!/^[a-z][a-z0-9_]{2,62}$/.test(target)) {
    return [{ path: 'name', message: 'Give the query a name: 3 to 63 lowercase letters, digits or underscores, starting with a letter.' }]
  }
  return { document, target }
}

/**
 * A data query's JSON (`/library/data-queries/:name/edit[?from=N]`, `/library/new/data-query`), with what saving
 * approves beside it. The platform checks the text after typing stops and explains it; the explanation is never shown
 * for text it wasn't written from. Saving makes the next version, which every caller gets from its next call.
 */
export function DataQueryEditor({
  name,
  from,
  draft = null,
  onSaved,
  onCancel,
  onNavigate,
  onRedirect = onCancel,
}: {
  name: string | null // null: a new query, named by the name in its document
  from: number | null
  draft?: number | null // an assistant draft to open (?draft=)
  onSaved: (href: string, notice: Notice) => void
  onCancel: (href: string) => void
  onNavigate: (href: string) => void
  onRedirect?: (href: string) => void // replaces this page in the history (a draft of a query saved since)
}) {
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [text, setText] = useState('')
  // The platform's answer, kept with the text it was for: shown only while the editor still holds that text.
  const [checked, setChecked] = useState<{ text: string; attempt: number; check: Check } | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [saveProblems, setSaveProblems] = useState<Problem[] | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const textarea = useRef<HTMLTextAreaElement>(null)
  const problemsHeading = useRef<HTMLHeadingElement>(null)
  const label = name ?? 'the new data query'

  // The latest callback, without reloading when the parent re-renders.
  const redirect = useRef(onRedirect)
  useEffect(() => {
    redirect.current = onRedirect
  })

  useEffect(() => {
    let current = true
    ;(draft !== null ? loadDraft(name, draft) : loadBase(name, from))
      .then((result) => {
        if (!current) return
        if (result.draft && name === null && result.draft.latest_version !== null) {
          // Saved since the assistant drafted it: edit it over that version instead.
          redirect.current(`${dataQueryHref(result.draft.slug)}/edit?draft=${result.draft.id}`)
          return
        }
        setLoaded(result)
        setText(result.shown)
      })
      .catch((error) => current && setLoadError(error instanceof Error && !(error instanceof ApiError) ? error.message : describeError(error)))
    return () => {
      current = false
    }
  }, [name, from, draft])

  // Check the text once typing stops; a response for older text is dropped.
  const prepared = loaded ? prepare(text, name) : null
  const sendable = prepared && !Array.isArray(prepared) ? prepared : null
  useEffect(() => {
    if (!sendable) return
    let current = true
    const timer = window.setTimeout(() => {
      const answer = (check: Check) => current && setChecked({ text, attempt, check })
      checkDataQuery(sendable.target, sendable.document)
        .then((result) => answer({ state: 'ok', explanation: result.explanation }))
        .catch((error) => {
          if (error instanceof ApiError && error.status === 422) answer({ state: 'invalid', problems: error.errors.map(splitError) })
          else answer({ state: 'failed', reason: describeError(error) })
        })
    }, CHECK_DELAY_MS)
    return () => {
      current = false
      window.clearTimeout(timer)
    }
    // sendable is derived from text and name, which are listed
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text, name, loaded, attempt])
  const check: Check = Array.isArray(prepared)
    ? { state: 'invalid', problems: prepared }
    : checked && checked.text === text && checked.attempt === attempt
      ? checked.check
      : { state: 'checking' }

  // A draft is unsaved work from the start; otherwise the edit is, once it differs from what the editor opened with.
  const dirty = loaded !== null && (loaded.draft !== undefined || text !== loaded.shown)

  useEffect(() => {
    if (!dirty) return
    const question = draft !== null ? `Leave without saving draft #${draft}?` : `Discard your unsaved edit of ${label}?`
    setLeaveGuard(() => window.confirm(question))
    const onUnload = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', onUnload)
    return () => {
      setLeaveGuard(null)
      window.removeEventListener('beforeunload', onUnload)
    }
  }, [dirty, label, draft])

  // Focus moves to the problems only after a save is refused, never while the check follows typing.
  useEffect(() => {
    if (saveProblems && saveProblems.length > 0) problemsHeading.current?.focus()
  }, [saveProblems])

  function edit(next: string) {
    setText(next)
    setSaveProblems(null)
  }

  function format() {
    try {
      edit(JSON.stringify(JSON.parse(text), null, 2))
    } catch {
      // nothing to format until it parses; the problems say why
    }
  }

  async function save() {
    setFailure(null)
    const prepared = prepare(text, name)
    if (Array.isArray(prepared)) {
      setSaveProblems(prepared)
      return
    }
    setSaving(true)
    try {
      if (name === null) {
        const taken = await getDataQuery(prepared.target).then(
          () => true,
          (error) => (error instanceof ApiError && error.status === 404 ? false : Promise.reject(error)),
        )
        if (taken) {
          setSaveProblems([{ path: 'name', message: `'${prepared.target}' already exists: open it to edit it, or choose another name.` }])
          return
        }
      }
      const { saved, created } = await saveDataQuery(prepared.target, prepared.document)
      const intervening =
        created && loaded?.latest != null && saved.version > loaded.latest + 1
          ? ` Version ${loaded.latest + 1} was saved by someone else after you opened version ${loaded.from}; yours is the newest.`
          : ''
      setLeaveGuard(null)
      onSaved(
        dataQueryHref(prepared.target),
        created
          ? { tone: 'ok', text: `Saved as version ${saved.version}. Callers get it from their next call.${intervening}` }
          : { tone: 'info', text: `No changes: identical to version ${saved.version}, so nothing was saved.` },
      )
    } catch (error) {
      if (error instanceof ApiError && error.status === 422) setSaveProblems(error.errors.map(splitError))
      else if (error instanceof ApiError && error.status === 409) {
        setFailure(`${error.summary} Your edit is still here; open the latest version in a new tab to compare, then save again.`)
      } else setFailure(`Could not save: ${describeError(error)} Your edit is still here.`)
    } finally {
      setSaving(false)
    }
  }

  const backHref = draft !== null ? '/library/assistant' : name ? dataQueryHref(name, { version: from }) : '/library'
  if (loadError) {
    return (
      <article className="page">
        <h1>Editing {label}</h1>
        <p className="banner banner-error" role="alert">
          {draft !== null ? `Draft #${draft} could not be loaded: ` : `Could not load ${label}: `}
          {loadError}
        </p>
        <button type="button" className="secondary" onClick={() => onCancel(backHref)}>
          Back
        </button>
      </article>
    )
  }
  if (!loaded) {
    return (
      <article className="page">
        <p className="muted">Loading {label}…</p>
      </article>
    )
  }

  const fromOlder = loaded.from !== null && loaded.latest !== null && loaded.from !== loaded.latest
  const problems = saveProblems ?? (check.state === 'invalid' ? check.problems : null)
  const describedBy = saveProblems && saveProblems.length > 0 ? 'problems-heading' : check.state === 'invalid' ? 'live-problems' : undefined
  const scan = scanJson(text)
  const located = (problems ?? []).map((problem) => {
    const offset = problem.offset ?? (problem.path !== null ? locate(scan, problem.path)?.span.start : undefined)
    return { problem, offset, line: offset !== undefined ? lineColumn(text, offset).line : null }
  })
  const target = sendable?.target ?? name ?? ''
  const existing = check.state === 'ok' ? check.explanation.latest_version : loaded.latest

  const problemList = (
    <ul className="problems-list">
      {located.map(({ problem, line, offset }, index) => (
        <li key={index}>
          <span className="problem-where">{problem.path ?? 'Document'}</span>
          <span className="problem-message">{problem.message}</span>
          <span className="problem-links">
            {line !== null && offset !== undefined && (
              <button type="button" className="link-button" onClick={() => textarea.current && selectLine(textarea.current, offset)}>
                Line {line}
              </button>
            )}
          </span>
        </li>
      ))}
    </ul>
  )

  return (
    <article className="page definition-editor has-explanation">
      <header className="coverage-header">
        <div>
          <h1>{name ? <>Editing <code>{name}</code></> : 'New data query'}</h1>
          <p className="muted small">
            {loaded.draft
              ? 'An assistant draft: see below what it changes.'
              : name
              ? `From version ${loaded.from}. Saving makes version ${(existing ?? 0) + 1}; earlier versions never change.`
              : 'Saving makes version 1 of the name in the document.'}
          </p>
        </div>
        <div className="coverage-actions">
          <button type="button" onClick={() => void save()} disabled={saving || (name !== null && !dirty && !fromOlder)}>
            {saving ? 'Saving…' : 'Save'}
          </button>
          <button type="button" className="secondary" onClick={() => onCancel(backHref)}>
            Cancel
          </button>
        </div>
      </header>
      {name !== null && !dirty && !fromOlder && <p className="muted small">No changes yet.</p>}
      {loaded.draft && (
        <DraftBanner
          noun="data query"
          draft={loaded.draft}
          latest={loaded.latest}
          versionHref={(version) => dataQueryHref(loaded.draft!.slug, { version })}
        />
      )}
      {fromOlder && !loaded.draft && (
        <p className="banner banner-info">
          You're editing version {loaded.from}; the latest is version {loaded.latest}. Saving makes it the newest version.
        </p>
      )}
      {dirty && loaded.from !== null && (
        <EditChanges
          version={loaded.from}
          open={loaded.draft !== undefined}
          before={JSON.parse(loaded.text) as Record<string, unknown>}
          after={asObject(text)}
        />
      )}
      {failure && (
        <p className="banner banner-error" role="alert">
          {failure}
        </p>
      )}
      {saveProblems && saveProblems.length > 0 && (
        <section className="problems panel" aria-labelledby="problems-heading">
          <h2 id="problems-heading" tabIndex={-1} ref={problemsHeading}>
            {saveProblems.length} problem{saveProblems.length === 1 ? '' : 's'}. Nothing was saved.
          </h2>
          {problemList}
        </section>
      )}
      <div className="editor-layout">
        <section className="panel draft-approval query-approval" aria-labelledby="draft-approval-heading">
          <h2 id="draft-approval-heading">What saving approves</h2>
          <p className="muted small" role="status">
            {check.state === 'checking' && 'Checking…'}
            {check.state === 'ok' && 'Checked by the platform against the editor; it follows your edits.'}
            {check.state === 'invalid' && 'Fix these to see what saving approves.'}
          </p>
          {/* Live problems stay in this column, so the JSON beside them never moves while typing. */}
          {check.state === 'invalid' && !saveProblems && (
            <div className="problems" id="live-problems">
              <h3>
                {check.problems.length} problem{check.problems.length === 1 ? '' : 's'}. Saving would be refused.
              </h3>
              {problemList}
            </div>
          )}
          {check.state === 'failed' && (
            <p className="warning" role="alert">
              Couldn't check with the platform: {check.reason}{' '}
              <button type="button" className="link-button" onClick={() => setAttempt(attempt + 1)}>
                Try again
              </button>
            </p>
          )}
          {check.state === 'ok' && (
            <>
              <p className="small">
                {existing === null ? (
                  <>
                    Saving makes <code>{target}</code> a tool at once, with no restart: any workflow's tool step can call
                    it, and any agent skill that lists it.
                  </>
                ) : name === null ? (
                  <span className="warning">
                    <code>{target}</code> already exists (version {existing}): open it to edit it, or choose another name.
                  </span>
                ) : (
                  <>
                    Saving makes version {existing + 1}. Runs don't pin a query's version: its callers get this version from
                    their next call, including workflows that start by themselves.
                  </>
                )}
              </p>
              <QueryExplanation name={target} explanation={check.explanation} onNavigate={onNavigate} />
            </>
          )}
        </section>
        <div className="editor-fields">
          <div className="field">
            <div className="editor-label-row">
              <label htmlFor="data-query-json">Data query (JSON)</label>
              <button type="button" className="link-button" onClick={format}>
                Format JSON
              </button>
            </div>
            <textarea
              id="data-query-json"
              ref={textarea}
              className="code-input definition-json"
              rows={30}
              spellCheck={false}
              value={text}
              aria-invalid={problems && problems.length > 0 ? true : undefined}
              aria-describedby={describedBy}
              onChange={(event) => edit(event.target.value)}
            />
          </div>
        </div>
      </div>
    </article>
  )
}
