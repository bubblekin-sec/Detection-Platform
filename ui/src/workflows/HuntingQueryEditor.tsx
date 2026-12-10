import { useEffect, useRef, useState } from 'react'

import {
  ApiError,
  checkHuntingQuery,
  describeError,
  getDraft,
  getHuntingQuery,
  listHuntingQueryVersions,
  saveHuntingQuery,
  type Draft,
  type HuntingExplanation as Explanation,
} from '../api'
import { huntingQueryHref, setLeaveGuard } from '../routes'
import { splitError, type Notice } from './definitions'
import { EditChanges } from './DocumentChanges'
import { DraftBanner } from './DraftBanner'
import { HuntingExplanation } from './HuntingExplanation'
import { lineColumn, locate, scanJson, selectLine } from './jsonLocate'

const MAX_QUERY_CHARS = 8000
const CHECK_DELAY_MS = 400
const NO_INPUTS = JSON.stringify({ type: 'object', properties: {} }, null, 2)
const KNOWN = ['name', 'description', 'platform', 'query', 'lookback_hours', 'limit', 'input_schema']
const TEMPLATE: Record<string, unknown> = {
  description: 'Process starts on one device in the last day.',
  platform: 'defender',
  query: 'DeviceProcessEvents\n| where DeviceName =~ host\n| project Timestamp, DeviceName, FileName, ProcessCommandLine',
  lookback_hours: 24,
  input_schema: { type: 'object', required: ['host'], properties: { host: { type: 'string', maxLength: 100 } } },
}

/** The form's fields as text, as typed: what the server reads is built from them by `build`. */
interface Form {
  name: string // only for a new query; an existing one keeps its name
  description: string
  platform: string
  query: string
  lookback: string
  limit: string // blank: none of its own
  schema: string // the input schema as JSON
}

interface Loaded {
  form: Form // what the editor opens with
  extra: Record<string, unknown> // keys the form has no field for: kept and sent so the server names them, removable
  from: number | null
  latest: number | null
  saved?: Record<string, unknown> // version `from` as stored
  draft?: Draft // an assistant draft the form opened with
}

function toForm(document: Record<string, unknown>): Form {
  const text = (value: unknown) => (typeof value === 'string' ? value : value === undefined || value === null ? '' : String(value))
  return {
    name: text(document.name),
    description: text(document.description),
    platform: text(document.platform) || 'defender',
    query: text(document.query),
    lookback: text(document.lookback_hours),
    limit: text(document.limit),
    schema: document.input_schema === undefined ? NO_INPUTS : JSON.stringify(document.input_schema, null, 2),
  }
}

/** The keys the form has no field for. */
function extraOf(document: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(Object.entries(document).filter(([key]) => !KNOWN.includes(key)))
}

async function load(name: string | null, from: number | null): Promise<Loaded> {
  if (name === null) return { form: { ...toForm(TEMPLATE), name: '' }, extra: {}, from: null, latest: null }
  const [found, versions] = await Promise.all([getHuntingQuery(name, from ?? undefined), listHuntingQueryVersions(name)])
  return { form: toForm(found.document), extra: extraOf(found.document), saved: found.document, from: found.version, latest: versions[0]?.version ?? found.version }
}

/** An assistant draft over the latest version of its query (or none, for a new one). */
async function loadDraft(name: string | null, id: number): Promise<Loaded> {
  const draft = await getDraft(id)
  if (draft.kind !== 'hunting_query' || (name !== null && draft.slug !== name)) {
    throw new Error(`draft #${id} is the ${draft.kind.replace('_', ' ')} '${draft.slug}', not this hunting query.`)
  }
  const base = name === null || draft.latest_version === null ? await load(null, null) : await load(name, null)
  return { ...base, form: toForm(draft.document), extra: extraOf(draft.document), draft }
}

interface Problem {
  path: string | null
  message: string
  offset?: number // where in the input schema's JSON, when it is about it
}

/** A number as typed: the number when it is a whole one, otherwise the text, for the server to say what's wrong. */
function whole(text: string): number | string {
  return /^-?\d+$/.test(text.trim()) ? Number(text.trim()) : text
}

/** The document and the name it is saved under, or the problems that stop it being sent. */
function build(form: Form, extra: Record<string, unknown>, name: string | null) {
  const scan = scanJson(form.schema)
  if (scan.error) {
    return [{ path: 'input_schema', message: `Not valid JSON: ${scan.error.message}.`, offset: scan.error.offset }]
  }
  const target = name ?? form.name.trim()
  if (!/^[a-z][a-z0-9_]{2,62}$/.test(target)) {
    return [{ path: 'name', message: 'Give the query a name: 3 to 63 lowercase letters, digits or underscores, starting with a letter.' }]
  }
  const document: Record<string, unknown> = {
    ...extra,
    name: target,
    description: form.description,
    platform: form.platform,
    query: form.query,
    lookback_hours: whole(form.lookback),
    input_schema: JSON.parse(form.schema),
  }
  if (form.limit.trim()) document.limit = whole(form.limit)
  return { document, target }
}

/** Whether the input schema's text declares any input (unparsable text counts: it isn't empty). */
function holdsInputs(schema: string): boolean {
  try {
    const parsed = JSON.parse(schema) as { properties?: Record<string, unknown> }
    return Object.keys(parsed.properties ?? {}).length > 0
  } catch {
    return schema.trim() !== ''
  }
}

/** Which field a problem belongs to, by the first segment of its path; null: the document as a whole. */
function fieldOf(problem: Problem): string | null {
  const first = problem.path?.split('.')[0] ?? null
  return first && KNOWN.includes(first) ? first : null
}

type Check =
  | { state: 'checking' }
  | { state: 'ok'; explanation: Explanation }
  | { state: 'invalid'; problems: Problem[] }
  | { state: 'failed'; reason: string }

/**
 * A hunting query as a form (`/library/hunting-queries/:name/edit[?from=N]`, `/library/new/hunting-query`): the
 * query is a real multi-line code field, not a JSON string, with what saving approves beside it. The platform checks
 * the form after typing stops and explains it; the explanation is never shown for a form it wasn't written from.
 * Saving makes the next version, which a workflow's fixed step runs against the live tenant from its next call.
 */
export function HuntingQueryEditor({
  name,
  from,
  draft = null,
  onSaved,
  onCancel,
  onNavigate,
  onRedirect = onCancel,
}: {
  name: string | null // null: a new query, named in the form
  from: number | null
  draft?: number | null // an assistant draft to open (?draft=)
  onSaved: (href: string, notice: Notice) => void
  onCancel: (href: string) => void
  onNavigate: (href: string) => void
  onRedirect?: (href: string) => void // replaces this page in the history (a draft of a query saved since)
}) {
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [form, setForm] = useState<Form | null>(null)
  const [extra, setExtra] = useState<Record<string, unknown>>({})
  const [checked, setChecked] = useState<{ key: string; attempt: number; check: Check } | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [saveProblems, setSaveProblems] = useState<Problem[] | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const schemaField = useRef<HTMLTextAreaElement>(null)
  const problemsHeading = useRef<HTMLHeadingElement>(null)
  const label = name ?? 'the new hunting query'

  // The latest callback, without reloading when the parent re-renders.
  const redirect = useRef(onRedirect)
  useEffect(() => {
    redirect.current = onRedirect
  })

  useEffect(() => {
    let current = true
    ;(draft !== null ? loadDraft(name, draft) : load(name, from))
      .then((result) => {
        if (!current) return
        if (result.draft && name === null && result.draft.latest_version !== null) {
          // Saved since the assistant drafted it: edit it over that version instead.
          redirect.current(`${huntingQueryHref(result.draft.slug)}/edit?draft=${result.draft.id}`)
          return
        }
        setLoaded(result)
        setForm(result.form)
        setExtra(result.extra)
      })
      .catch((error) =>
        current && setLoadError(error instanceof Error && !(error instanceof ApiError) ? error.message : describeError(error)))
    return () => {
      current = false
    }
  }, [name, from, draft])

  // Check the form once typing stops; an answer for an older form is dropped.
  const key = form ? JSON.stringify({ form, extra }) : ''
  const built = form && loaded ? build(form, extra, name) : null
  const sendable = built && !Array.isArray(built) ? built : null
  useEffect(() => {
    if (!sendable) return
    let current = true
    const timer = window.setTimeout(() => {
      const answer = (check: Check) => current && setChecked({ key, attempt, check })
      checkHuntingQuery(sendable.target, sendable.document)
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
    // sendable is derived from the form, which `key` stands for
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, name, loaded, attempt])
  const check: Check = Array.isArray(built)
    ? { state: 'invalid', problems: built }
    : checked && checked.key === key && checked.attempt === attempt
      ? checked.check
      : { state: 'checking' }

  // A draft is unsaved work from the start; otherwise the edit is, once it differs from what the form opened with.
  const dirty =
    loaded !== null && (loaded.draft !== undefined || key !== JSON.stringify({ form: loaded.form, extra: loaded.extra }))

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

  function edit(change: Partial<Form>) {
    setForm((previous) => (previous ? { ...previous, ...change } : previous))
    setSaveProblems(null)
  }

  async function save() {
    if (!form || !loaded) return
    setFailure(null)
    const prepared = build(form, extra, name)
    if (Array.isArray(prepared)) {
      setSaveProblems(prepared)
      return
    }
    setSaving(true)
    try {
      if (name === null) {
        const taken = await getHuntingQuery(prepared.target).then(
          () => true,
          (error) => (error instanceof ApiError && error.status === 404 ? false : Promise.reject(error)),
        )
        if (taken) {
          setSaveProblems([{ path: 'name', message: `'${prepared.target}' already exists: open it to edit it, or choose another name.` }])
          return
        }
      }
      const { saved, created } = await saveHuntingQuery(prepared.target, prepared.document)
      const intervening =
        created && loaded.latest != null && saved.version > loaded.latest + 1
          ? ` Version ${loaded.latest + 1} was saved by someone else after you opened version ${loaded.from}; yours is the newest.`
          : ''
      setLeaveGuard(null)
      onSaved(
        huntingQueryHref(prepared.target),
        created
          ? { tone: 'ok', text: `Saved as version ${saved.version}. Workflows that call it run it from their next call.${intervening}` }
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

  const backHref = draft !== null ? '/library/assistant' : name ? huntingQueryHref(name, { version: from }) : '/library'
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
  if (!loaded || !form) {
    return (
      <article className="page">
        <p className="muted">Loading {label}…</p>
      </article>
    )
  }

  const fromOlder = loaded.from !== null && loaded.latest !== null && loaded.from !== loaded.latest
  const problems = saveProblems ?? (check.state === 'invalid' ? check.problems : null)
  const schemaScan = scanJson(form.schema)
  const schemaOffset = (problem: Problem) =>
    problem.offset ??
    (problem.path?.startsWith('input_schema')
      ? locate(schemaScan, problem.path.replace(/^input_schema\.?/, ''))?.span.start
      : undefined)
  // The saved version as this form would send it: a stored `limit: null` is the same as the blank field.
  const savedForm = loaded.saved && build(toForm(loaded.saved), extraOf(loaded.saved), name)
  const saved = savedForm && !Array.isArray(savedForm) ? savedForm.document : loaded.saved
  const target = sendable?.target ?? name ?? form.name
  const existing = check.state === 'ok' ? check.explanation.latest_version : loaded.latest
  const isXsiam = form.platform === 'xsiam'
  // Field messages appear only after a refused save, so the fields above the query don't move while typing.
  const fieldProblems = (field: string) => (saveProblems ?? []).filter((problem) => fieldOf(problem) === field)
  const invalid = (field: string) => (fieldProblems(field).length > 0 ? true : undefined)
  const fieldError = (field: string) =>
    fieldProblems(field).map((problem, index) => (
      <p key={index} className="field-error" id={index === 0 ? `${field}-error` : undefined}>
        Problem: {problem.path && problem.path !== field ? `${problem.path.slice(field.length + 1)}: ` : ''}
        {problem.message}
      </p>
    ))
  const describedBy = (field: string) => (fieldProblems(field).length > 0 ? `${field}-error` : undefined)

  const problemList = (
    <ul className="problems-list">
      {(problems ?? []).map((problem, index) => {
        const offset = fieldOf(problem) === 'input_schema' ? schemaOffset(problem) : undefined
        return (
          <li key={index}>
            <span className="problem-where">{problem.path ?? 'Document'}</span>
            <span className="problem-message">{problem.message}</span>
            <span className="problem-links">
              {offset !== undefined && !isXsiam && (
                <button
                  type="button"
                  className="link-button"
                  onClick={() => schemaField.current && selectLine(schemaField.current, offset)}
                >
                  Inputs line {lineColumn(form.schema, offset).line}
                </button>
              )}
            </span>
          </li>
        )
      })}
    </ul>
  )

  return (
    <article className="page definition-editor has-explanation hunting-editor">
      <header className="coverage-header">
        <div>
          <h1>{name ? <>Editing <code>{name}</code></> : 'New hunting query'}</h1>
          <p className="muted small">
            {loaded.draft
              ? 'An assistant draft: read below what it sends before you save it.'
              : name
                ? `From version ${loaded.from}. Saving makes version ${(existing ?? 0) + 1}; earlier versions never change.`
                : 'Saving makes version 1 of the name below.'}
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
          noun="hunting query"
          draft={loaded.draft}
          latest={loaded.latest}
          versionHref={(version) => huntingQueryHref(loaded.draft!.slug, { version })}
        />
      )}
      {fromOlder && !loaded.draft && (
        <p className="banner banner-info">
          You're editing version {loaded.from}; the latest is version {loaded.latest}. Saving makes it the newest version.
        </p>
      )}
      {dirty && saved && loaded.from !== null && (
        <EditChanges version={loaded.from} open={loaded.draft !== undefined} before={saved} after={sendable?.document ?? null} />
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
            {check.state === 'ok' && 'Checked by the platform against the form; it follows your edits.'}
            {check.state === 'invalid' && 'Fix these to see what saving approves.'}
          </p>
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
              {check.explanation.inputs_changed && name !== null && (
                <p className="warning">{check.explanation.notices[check.explanation.notices.length - 1]}</p>
              )}
              <p className="small">
                {existing === null ? (
                  <>
                    Saving lets a workflow's fixed step run this text against the live {check.explanation.platform_name}{' '}
                    tenant, as <code>{target}</code>, at once and with no restart. Agents can't call it.
                  </>
                ) : name === null ? (
                  <span className="warning">
                    <code>{target}</code> already exists (version {existing}): open it to edit it, or choose another name.
                  </span>
                ) : (
                  <>
                    Saving makes version {existing + 1}. Workflows that call it run it against the live{' '}
                    {check.explanation.platform_name} tenant from their next call.
                  </>
                )}
              </p>
              <HuntingExplanation
                explanation={check.explanation}
                onNavigate={onNavigate}
                foldText
                skipLastNotice={check.explanation.inputs_changed && name !== null}
              />
            </>
          )}
        </section>
        <div className="editor-fields">
          {name === null && (
            <div className="field">
              <label htmlFor="hunting-name">Name</label>
              <input
                id="hunting-name"
                value={form.name}
                spellCheck={false}
                aria-invalid={invalid('name')}
                aria-describedby={describedBy('name')}
                onChange={(event) => edit({ name: event.target.value })}
              />
              <p className="muted small">Lowercase letters, digits and underscores: the tool name workflows call.</p>
              {fieldError('name')}
            </div>
          )}
          <div className="field">
            <label htmlFor="hunting-description">Description</label>
            <textarea
              id="hunting-description"
              className="prose-input"
              rows={2}
              value={form.description}
              aria-invalid={invalid('description')}
              aria-describedby={describedBy('description')}
              onChange={(event) => edit({ description: event.target.value })}
            />
            {fieldError('description')}
          </div>
          <div className="hunting-editor-row">
            <div className="field">
              <label htmlFor="hunting-platform">Platform</label>
              <select
                id="hunting-platform"
                value={form.platform}
                aria-invalid={invalid('platform')}
                aria-describedby={describedBy('platform')}
                onChange={(event) => edit({ platform: event.target.value })}
              >
                <option value="defender">Defender XDR (KQL)</option>
                <option value="xsiam">XSIAM (XQL)</option>
              </select>
              {fieldError('platform')}
            </div>
            <div className="field">
              <label htmlFor="hunting-lookback">Lookback (hours)</label>
              <input
                id="hunting-lookback"
                type="number"
                min={1}
                value={form.lookback}
                aria-invalid={invalid('lookback_hours')}
                aria-describedby={describedBy('lookback_hours')}
                onChange={(event) => edit({ lookback: event.target.value })}
              />
              <p className="muted small">Sent as the time range; the platform's maximum applies.</p>
              {fieldError('lookback_hours')}
            </div>
            <div className="field">
              <label htmlFor="hunting-limit">Row limit (optional)</label>
              <input
                id="hunting-limit"
                type="number"
                min={1}
                value={form.limit}
                aria-invalid={invalid('limit')}
                aria-describedby={describedBy('limit')}
                onChange={(event) => edit({ limit: event.target.value })}
              />
              <p className="muted small">The platform's cap applies whatever this says.</p>
              {fieldError('limit')}
            </div>
          </div>
          <div className="field">
            <div className="editor-label-row">
              <label htmlFor="hunting-query">Query ({isXsiam ? 'XQL' : 'KQL'})</label>
              <span className={form.query.length > MAX_QUERY_CHARS ? 'warning small' : 'muted small'}>
                {form.query.length.toLocaleString('en-GB')} / {MAX_QUERY_CHARS.toLocaleString('en-GB')}
              </span>
            </div>
            <textarea
              id="hunting-query"
              className="code-input definition-json hunting-query-input"
              rows={20}
              wrap="off"
              spellCheck={false}
              value={form.query}
              aria-invalid={invalid('query')}
              aria-describedby={describedBy('query')}
              onChange={(event) => edit({ query: event.target.value })}
            />
            {fieldError('query')}
          </div>
          <div className="field">
            <label htmlFor="hunting-inputs">Inputs (JSON Schema)</label>
            {isXsiam ? (
              <p className="muted small">
                XSIAM queries take no inputs: XQL has no let statement to bind them to.
                {holdsInputs(form.schema) && (
                  <>
                    {' '}
                    Inputs written for Defender XDR are still here, and saving would refuse them.{' '}
                    <button type="button" className="link-button" onClick={() => edit({ schema: NO_INPUTS })}>
                      Remove the inputs
                    </button>
                  </>
                )}
              </p>
            ) : (
              <p className="muted small">
                Each value a workflow step passes is written as a literal in a let line ahead of the query.
              </p>
            )}
            <textarea
              id="hunting-inputs"
              ref={schemaField}
              className="code-input"
              rows={8}
              spellCheck={false}
              hidden={isXsiam}
              value={form.schema}
              aria-invalid={invalid('input_schema')}
              aria-describedby={describedBy('input_schema')}
              onChange={(event) => edit({ schema: event.target.value })}
            />
            {fieldError('input_schema')}
          </div>
          {Object.keys(extra).length > 0 && (
            <div className="field">
              <p className="small">
                The document also holds keys this form has no field for. The platform refuses any it doesn't know;
                remove them to save.
              </p>
              <ul className="plain-list">
                {Object.entries(extra).map(([extraKey, value]) => (
                  <li key={extraKey}>
                    <code>{extraKey}</code>: <code>{JSON.stringify(value)}</code>{' '}
                    <button
                      type="button"
                      className="link-button"
                      aria-label={`Remove ${extraKey}`}
                      onClick={() => {
                        setExtra((previous) => Object.fromEntries(Object.entries(previous).filter(([k]) => k !== extraKey)))
                        setSaveProblems(null)
                      }}
                    >
                      Remove
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>
    </article>
  )
}

