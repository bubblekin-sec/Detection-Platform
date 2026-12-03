import { lazy, Suspense, useEffect, useRef, useState } from 'react'

import {
  ApiError,
  describeError,
  getDefinition,
  listDefinitionVersions,
  saveDefinition,
  type DefinitionKind,
} from '../api'
import { definitionHref, setLeaveGuard } from '../routes'
import { GraphBoundary } from './GraphBoundary'
import { describePath, splitError, stepOfPath, type Notice, type WorkflowDoc } from './definitions'
import { lineColumn, lineSpan, locate, scanJson } from './jsonLocate'

const WorkflowGraph = lazy(() => import('./WorkflowGraph'))

const TEMPLATES: Record<DefinitionKind, Record<string, unknown>> = {
  workflow: {
    slug: 'new-workflow',
    name: 'New workflow',
    description: '',
    inputs: [{ name: 'article_id', type: 'integer', description: 'The article to read.' }],
    limits: { token_budget: 100000 },
    steps: [{ id: 'article', type: 'tool', tool: 'get_article', input: { article_id: '$input.article_id' } }],
  },
  skill: {
    slug: 'new-skill',
    name: 'New skill',
    description: '',
    model_tier: 'fast',
    limits: { max_output_tokens: 2000 },
    input_schema: { type: 'object', required: ['text'], properties: { text: { type: 'string' } } },
    output_schema: { type: 'object', required: ['summary'], properties: { summary: { type: 'string' } } },
    instructions: 'Say what the model should do with its input, and what to return.',
  },
}

interface Problem {
  path: string | null
  message: string
  offset?: number // a syntax error's position, which has no path
}

/** A skill's instructions are edited in their own box, not in the JSON: problems with them point there. */
function isInstructions(kind: DefinitionKind, path: string | null): boolean {
  return kind === 'skill' && path !== null && path.split('.')[0] === 'instructions'
}

/** The graph preview takes any object; a document whose fields have the wrong types is caught by GraphBoundary. */
function asPreview(text: string): WorkflowDoc | null {
  const parsed: unknown = JSON.parse(text)
  return typeof parsed === 'object' && parsed !== null && !Array.isArray(parsed) ? (parsed as WorkflowDoc) : null
}

interface Loaded {
  text: string
  instructions: string // skills only: edited as prose, put back on save
  from: number | null // the version the edit started from
  latest: number | null // the latest version when the editor opened
}

function split(kind: DefinitionKind, document: Record<string, unknown>): { text: string; instructions: string } {
  if (kind === 'skill') {
    const { instructions, ...rest } = document
    return { text: JSON.stringify(rest, null, 2), instructions: typeof instructions === 'string' ? instructions : '' }
  }
  return { text: JSON.stringify(document, null, 2), instructions: '' }
}

/**
 * The definition editor (`/library/{kind}s/:slug/edit[?from=N]`, `/library/new/{kind}`): the JSON in a text area
 * (skill instructions in their own), problems listed above it with the line each one is on. Saving always makes the
 * next version, whichever version the edit started from; an identical document saves nothing.
 */
export function DefinitionEditor({
  kind,
  slug,
  from,
  onSaved,
  onCancel,
}: {
  kind: DefinitionKind
  slug: string | null // null: a new definition, named by the slug in its document
  from: number | null
  onSaved: (href: string, notice: Notice) => void
  onCancel: (href: string) => void
}) {
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [text, setText] = useState('')
  const [instructions, setInstructions] = useState('')
  const [problems, setProblems] = useState<Problem[] | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [preview, setPreview] = useState<WorkflowDoc | null>(null)
  const textarea = useRef<HTMLTextAreaElement>(null)
  const prose = useRef<HTMLTextAreaElement>(null)
  const problemsHeading = useRef<HTMLHeadingElement>(null)
  const name = slug ?? `the new ${kind}`

  useEffect(() => {
    let current = true
    const load = slug
      ? Promise.all([getDefinition(kind, slug, from ?? undefined), listDefinitionVersions(kind, slug)]).then(
          ([found, versions]) => ({ ...split(kind, found.document), from: found.version, latest: versions[0]?.version ?? found.version }),
        )
      : Promise.resolve({ ...split(kind, TEMPLATES[kind]), from: null, latest: null })
    load
      .then((result) => {
        if (!current) return
        setLoaded(result)
        setText(result.text)
        if (kind === 'workflow') setPreview(asPreview(result.text)) // a saved document always parses
        setInstructions(result.instructions)
      })
      .catch((error) => current && setLoadError(describeError(error)))
    return () => {
      current = false
    }
  }, [kind, slug, from])

  const dirty = loaded !== null && (text !== loaded.text || instructions !== loaded.instructions)

  // Ask before leaving an unsaved edit: in-app links through the leave guard, closing the tab through the browser.
  useEffect(() => {
    if (!dirty) return
    setLeaveGuard(() => window.confirm(`Discard your unsaved edit of ${name}?`))
    const onUnload = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', onUnload)
    return () => {
      setLeaveGuard(null)
      window.removeEventListener('beforeunload', onUnload)
    }
  }, [dirty, name])

  // The graph preview follows the last text that parsed.
  function edit(next: string) {
    setText(next)
    if (kind !== 'workflow') return
    try {
      const parsed = asPreview(next)
      if (parsed) setPreview(parsed)
    } catch {
      // keep the last good one
    }
  }

  useEffect(() => {
    if (problems && problems.length > 0) problemsHeading.current?.focus()
  }, [problems])

  function goToLine(offset: number) {
    const element = textarea.current
    if (!element) return
    const { start, end } = lineSpan(text, offset)
    element.focus()
    element.setSelectionRange(start, end)
    // Bring the line into view: browsers scroll to the caret only on some selection changes.
    const lineHeight = parseFloat(getComputedStyle(element).lineHeight) || 18
    element.scrollTop = Math.max(0, (lineColumn(text, offset).line - 3) * lineHeight)
  }

  function format() {
    try {
      edit(JSON.stringify(JSON.parse(text), null, 2))
    } catch {
      // nothing to format until it parses; Save explains why
    }
  }

  async function save() {
    setFailure(null)
    const scan = scanJson(text)
    if (scan.error) {
      setProblems([{ path: null, message: `Not valid JSON: ${scan.error.message}.`, offset: scan.error.offset }])
      return
    }
    const parsed: unknown = JSON.parse(text)
    if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
      setProblems([{ path: null, message: 'The document must be a JSON object ({ … }).' }])
      return
    }
    const document: Record<string, unknown> = { ...(parsed as Record<string, unknown>), ...(kind === 'skill' ? { instructions } : {}) }
    const target = slug ?? (typeof document.slug === 'string' ? document.slug : '')
    if (!target) {
      setProblems([{ path: 'slug', message: 'Give the new definition a slug.' }])
      return
    }
    setSaving(true)
    try {
      if (!slug) {
        const taken = await getDefinition(kind, target).then(
          () => true,
          (error) => (error instanceof ApiError && error.status === 404 ? false : Promise.reject(error)),
        )
        if (taken) {
          setProblems([{ path: 'slug', message: `'${target}' already exists: open it to edit it, or choose another slug.` }])
          return
        }
      }
      const { saved, created } = await saveDefinition(kind, target, document)
      const intervening =
        created && loaded?.latest != null && saved.version > loaded.latest + 1
          ? ` Version ${loaded.latest + 1} was saved by someone else after you opened version ${loaded.from}; yours is the newest.`
          : ''
      setLeaveGuard(null)
      onSaved(
        definitionHref(kind, target),
        created
          ? { tone: 'ok', text: `Saved as version ${saved.version}.${intervening}` }
          : { tone: 'info', text: `No changes: identical to version ${saved.version}, so nothing was saved.` },
      )
    } catch (error) {
      if (error instanceof ApiError && error.status === 422) {
        setProblems(error.errors.map(splitError))
      } else {
        setFailure(`Could not save: ${describeError(error)} Your edit is still here.`)
      }
    } finally {
      setSaving(false)
    }
  }

  const backHref = slug ? definitionHref(kind, slug, { version: from }) : '/library'
  if (loadError) {
    return (
      <article className="page">
        <h1>Editing {name}</h1>
        <p className="banner banner-error" role="alert">
          Could not load {name}: {loadError}
        </p>
      </article>
    )
  }
  if (!loaded) {
    return (
      <article className="page">
        <p className="muted">Loading {name}…</p>
      </article>
    )
  }

  let current: Record<string, unknown> = {}
  try {
    current = JSON.parse(text) as Record<string, unknown>
  } catch {
    // problems are described against the last saved shape
  }
  const scan = scanJson(text)
  const located = (problems ?? []).map((problem) => {
    if (problem.offset !== undefined) return { problem, line: lineColumn(text, problem.offset).line, offset: problem.offset, exact: true }
    if (!problem.path || isInstructions(kind, problem.path)) return { problem, line: null }
    const found = locate(scan, problem.path)
    return { problem, line: found ? lineColumn(text, found.span.start).line : null, offset: found?.span.start, exact: found?.exact }
  })
  const stepProblems: Record<string, number> = {}
  for (const problem of problems ?? []) {
    const step = problem.path && stepOfPath(current as WorkflowDoc, problem.path)
    if (step) stepProblems[step] = (stepProblems[step] ?? 0) + 1
  }
  const fromOlder = loaded.from !== null && loaded.latest !== null && loaded.from !== loaded.latest

  return (
    <article className={`page definition-editor${kind === 'workflow' ? ' has-preview' : ''}`}>
      <header className="coverage-header">
        <div>
          <h1>{slug ? `Editing ${slug}` : `New ${kind}`}</h1>
          <p className="muted small">
            {slug
              ? `From version ${loaded.from}. Saving makes version ${(loaded.latest ?? 0) + 1}; earlier versions never change.`
              : 'Saving makes version 1 of the slug in the document.'}
          </p>
        </div>
        <div className="coverage-actions">
          <button type="button" onClick={() => void save()} disabled={saving || (slug !== null && !dirty && !fromOlder)}>
            {saving ? 'Saving…' : 'Save'}
          </button>
          <button type="button" className="secondary" onClick={() => onCancel(backHref)}>
            Cancel
          </button>
        </div>
      </header>
      {slug !== null && !dirty && !fromOlder && <p className="muted small">No changes yet.</p>}
      {fromOlder && (
        <p className="banner banner-info">
          You're editing version {loaded.from}; the latest is version {loaded.latest}. Saving makes it the newest version.
        </p>
      )}
      {failure && (
        <p className="banner banner-error" role="alert">
          {failure}
        </p>
      )}
      {problems && problems.length > 0 && (
        <section className="problems panel" aria-labelledby="problems-heading">
          <h2 id="problems-heading" tabIndex={-1} ref={problemsHeading}>
            {problems.length} problem{problems.length === 1 ? '' : 's'}. Nothing was saved.
          </h2>
          <ul className="problems-list">
            {located.map(({ problem, line, offset, exact }, index) => (
              <li key={index}>
                <span className="problem-where">
                  {problem.path ? describePath(current as WorkflowDoc, problem.path) : 'Document'}
                  {problem.path && problem.path !== describePath(current as WorkflowDoc, problem.path) && (
                    <code className="muted"> {problem.path}</code>
                  )}
                  {exact === false && <span className="muted"> (missing)</span>}
                </span>
                <span className="problem-message">{problem.message}</span>
                {line !== null && offset !== undefined && (
                  <button type="button" className="link-button" onClick={() => goToLine(offset)}>
                    Line {line}
                  </button>
                )}
                {isInstructions(kind, problem.path) && (
                  <button type="button" className="link-button" onClick={() => prose.current?.focus()}>
                    Go to instructions
                  </button>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
      <div className="editor-layout">
        <div className="editor-fields">
          {kind === 'skill' && (
            <div className="field">
              <label htmlFor="skill-instructions-input">Instructions</label>
              <textarea
                id="skill-instructions-input"
                ref={prose}
                className="prose-input"
                rows={16}
                value={instructions}
                onChange={(event) => setInstructions(event.target.value)}
              />
            </div>
          )}
          <div className="field">
            <div className="editor-label-row">
              <label htmlFor="definition-json">{kind === 'skill' ? 'Everything else (JSON)' : 'Definition (JSON)'}</label>
              <button type="button" className="link-button" onClick={format}>
                Format JSON
              </button>
            </div>
            <textarea
              id="definition-json"
              ref={textarea}
              className="code-input definition-json"
              rows={30}
              spellCheck={false}
              value={text}
              aria-invalid={problems && problems.length > 0 ? true : undefined}
              aria-describedby={problems && problems.length > 0 ? 'problems-heading' : undefined}
              onChange={(event) => edit(event.target.value)}
            />
          </div>
        </div>
        {kind === 'workflow' && preview && (
          <aside className="editor-preview" aria-label="Graph preview">
            <h2 className="small muted">Preview</h2>
            <GraphBoundary
              resetKey={preview}
              fallback="The graph can't be drawn until each step has the right shape. Save lists what to fix."
            >
              <Suspense fallback={<p className="muted">Loading graph…</p>}>
                <WorkflowGraph document={preview} selected={null} onSelect={() => {}} problems={stepProblems} />
              </Suspense>
            </GraphBoundary>
          </aside>
        )}
      </div>
    </article>
  )
}
