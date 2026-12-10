import { Fragment, lazy, Suspense, useEffect, useRef, useState, type FormEvent, type MouseEvent, type ReactNode, type RefObject } from 'react'

import {
  ApiError,
  ASSISTANT_WORKFLOW,
  describeError,
  getDefinition,
  listDefinitions,
  listDefinitionVersions,
  listWorkflowRuns,
  startWorkflowRun,
  type DefinitionKind,
  type DefinitionSummary,
  type DefinitionVersion,
  type VersionSummary,
  type WorkflowRunSummary,
} from '../api'
import { formatDate } from '../format'
import { definitionHref, followLink } from '../routes'
import { RUN_STATUS_TEXT } from './coverage'
import {
  agentLimitsText,
  allSteps,
  conditionText,
  describePath,
  splitError,
  KIND_TEXT,
  parseReference,
  queuedBy,
  referenceText,
  skillOf,
  triggerText,
  TIER_TEXT,
  DEFINITION_VIEWS as VIEWS,
  parseDefinitionView,
  type Notice,
  type SkillDoc,
  type WorkflowDoc,
  type WorkflowInputDoc,
} from './definitions'

import { DocumentChanges } from './DocumentChanges'
import { ArchivedBanner, ArchivePanel } from './ArchivePanel'
import { GraphBoundary } from './GraphBoundary'
import { SchemaFields } from './SchemaList'
import { HeldFires, LastFire } from './TriggerFires'

const WorkflowGraph = lazy(() => import('./WorkflowGraph'))

export type { Notice } from './definitions'

/**
 * One skill or workflow in the library (`/library/{kind}s/:slug[/versions/:n]?view=`): its latest version, or an
 * earlier one read-only, with Run (workflows) and Edit. Saving from the editor always makes the next version.
 */
export function DefinitionPage({
  kind,
  slug,
  version,
  search,
  notice,
  onNavigate,
  onOpenRun,
}: {
  kind: DefinitionKind
  slug: string
  version: number | null
  search: string
  notice?: Notice | null
  onNavigate: (href: string, options?: { keepScroll?: boolean }) => void
  onOpenRun: (runId: number) => void
}) {
  const view = parseDefinitionView(kind, search)
  const [definition, setDefinition] = useState<DefinitionVersion | null | undefined>(undefined)
  const [versions, setVersions] = useState<VersionSummary[]>([])
  const [skills, setSkills] = useState<DefinitionSummary[]>([])
  const [error, setError] = useState<string | null>(null)
  const [running, setRunning] = useState(false)
  const [archiving, setArchiving] = useState(false)
  const [selected, setSelected] = useState<string | null>(null)
  const focusPanelRef = useRef(false) // set when the step panel itself changes the selection
  const noticeRef = useRef<HTMLParagraphElement>(null)

  useEffect(() => {
    let current = true // the page remounts for another definition or version (App keys it)
    Promise.all([getDefinition(kind, slug, version ?? undefined), listDefinitionVersions(kind, slug)])
      .then(([found, all]) => {
        if (!current) return
        setDefinition(found)
        setVersions(all)
      })
      .catch((failure) => {
        if (!current) return
        setDefinition(null)
        setError(describeError(failure))
      })
    listDefinitions('skill')
      .then((list) => current && setSkills(list))
      .catch(() => {}) // tiers and "used by" are extras
    return () => {
      current = false
    }
  }, [kind, slug, version])

  useEffect(() => {
    if (notice && definition) noticeRef.current?.focus()
  }, [notice, definition])

  const go = (event: MouseEvent<HTMLAnchorElement>, href: string, keepScroll = false) =>
    followLink(event, () => onNavigate(href, { keepScroll }))
  const library = (
    <a className="back-link" href="/library" onClick={(event) => go(event, '/library')}>
      ← Library
    </a>
  )

  if (definition === undefined) {
    return (
      <article className="page">
        {library}
        <p className="muted">Loading {slug}…</p>
      </article>
    )
  }
  if (definition === null) {
    return (
      <article className="page">
        {library}
        <h1>{slug}</h1>
        <p className="banner banner-error" role="alert">
          {error}
        </p>
        {version !== null && (
          <a href={definitionHref(kind, slug)} onClick={(event) => go(event, definitionHref(kind, slug))}>
            Go to the latest version
          </a>
        )}
      </article>
    )
  }

  const latest = versions[0]?.version ?? definition.version
  const isLatest = definition.version === latest
  const shown = isLatest ? null : definition.version
  const editHref = `/library/${kind}s/${slug}/edit${isLatest ? '' : `?from=${definition.version}`}`
  const skillsBySlug = new Map(skills.map((skill) => [skill.slug, skill]))
  const skillLabel = (skill: string) => {
    const found = skillsBySlug.get(skill)
    return found ? `${skill} v${found.latest_version} · ${TIER_TEXT[found.model_tier ?? ''] ?? ''}` : skill
  }
  // Archiving is of the whole definition: the version on screen stays, with its new state.
  const changed = (result: DefinitionVersion) => {
    setDefinition({ ...definition, archived_at: result.archived_at, archived_by: result.archived_by })
    setArchiving(false)
    setRunning(false)
  }
  const viewHref = (id: string) => definitionHref(kind, slug, { version: shown, view: id === VIEWS[kind][0].id ? undefined : id })

  return (
    <article className="page definition-page">
      {library}
      <header className="coverage-header">
        <div>
          <h1>{definition.name}</h1>
          <p className="muted small">
            <code>{slug}</code> · {kind === 'workflow' ? 'Workflow' : 'Skill'} · v{definition.version}
            {isLatest ? ' (latest)' : ''} · saved {formatDate(definition.created_at)} by {definition.author} ·{' '}
            <a href={viewHref('history')} onClick={(event) => go(event, viewHref('history'), true)}>
              {versions.length} version{versions.length === 1 ? '' : 's'}
            </a>
          </p>
        </div>
        {!definition.archived_at && <div className="coverage-actions">
          {kind === 'workflow' && (
            <button type="button" aria-expanded={running} onClick={() => setRunning(!running)}>
              {isLatest ? 'Run' : `Run v${definition.version}`}
            </button>
          )}
          <a className="button secondary" href={editHref} onClick={(event) => go(event, editHref)}>
            {isLatest ? 'Edit' : 'Edit from this version'}
          </a>
          {isLatest && slug !== ASSISTANT_WORKFLOW && (
            <button type="button" className="secondary" aria-expanded={archiving} onClick={() => setArchiving(!archiving)}>
              Archive
            </button>
          )}
        </div>}
      </header>
      {definition.archived_at && <ArchivedBanner definition={definition} kind={kind} onDone={changed} />}
      {archiving && (
        <ArchivePanel
          definition={definition}
          kind={kind}
          usedBy={skillsBySlug.get(slug)?.used_by ?? []}
          onDone={changed}
          onCancel={() => setArchiving(false)}
        />
      )}

      {notice && (
        <p className={`banner banner-${notice.tone}`} role="status" tabIndex={-1} ref={noticeRef}>
          {notice.text}
        </p>
      )}
      {!isLatest && (
        <p className="banner banner-info">
          You're viewing version {definition.version} of {latest}.
          {kind === 'workflow' && ' Running it uses the latest version of each skill.'}{' '}
          <a href={definitionHref(kind, slug)} onClick={(event) => go(event, definitionHref(kind, slug))}>
            Go to latest
          </a>
        </p>
      )}
      {running && kind === 'workflow' && (
        <RunPanel
          slug={slug}
          version={definition.version}
          isLatest={isLatest}
          document={definition.document as WorkflowDoc}
          skillLabel={skillLabel}
          onQueued={onOpenRun}
          onOpenEditor={() => onNavigate(editHref)}
        />
      )}

      <nav className="tabs" aria-label="Views">
        {VIEWS[kind].map((candidate) => (
          <a
            key={candidate.id}
            className={candidate.id === view ? 'tab is-selected' : 'tab'}
            aria-current={candidate.id === view ? 'page' : undefined}
            href={viewHref(candidate.id)}
            onClick={(event) => go(event, viewHref(candidate.id), true)}
          >
            {candidate.label}
          </a>
        ))}
      </nav>

      {view === 'graph' && kind === 'workflow' && (
        <div className="graph-layout">
          <GraphBoundary resetKey={definition} fallback="Could not load the graph. Reload the page to try again; the JSON view has the definition.">
            <Suspense fallback={<p className="muted">Loading graph…</p>}>
              <WorkflowGraph
                document={definition.document as WorkflowDoc}
                selected={selected}
                onSelect={setSelected}
                skillLabel={skillLabel}
              />
            </Suspense>
          </GraphBoundary>
          <StepPanel
            document={definition.document as WorkflowDoc}
            selected={selected}
            onSelect={setSelected}
            skillLabel={skillLabel}
            agentText={(skill) => {
              const found = skillsBySlug.get(skill)
              return found ? agentLimitsText(found) : null
            }}
            onOpenSkill={(skill) => onNavigate(definitionHref('skill', skill))}
            focusPanelRef={focusPanelRef}
            triggerNote={
              isLatest && ((definition.document as WorkflowDoc).trigger?.type ?? 'manual') !== 'manual' ? (
                <LastFire slug={slug} type={(definition.document as WorkflowDoc).trigger!.type} runsHref={viewHref('runs')} onNavigate={onNavigate} />
              ) : null
            }
          />
        </div>
      )}
      {view === 'overview' && kind === 'skill' && (
        <SkillOverview
          document={definition.document as SkillDoc}
          usedBy={skillsBySlug.get(slug)?.used_by ?? null}
          onOpenWorkflow={(workflow) => onNavigate(definitionHref('workflow', workflow))}
        />
      )}
      {view === 'json' && <JsonView document={definition.document} />}
      {view === 'runs' && kind === 'workflow' && (
        <>
          <HeldFires slug={slug} onNavigate={onNavigate} />
          <RunsView slug={slug} onOpenRun={onOpenRun} />
        </>
      )}
      {view === 'history' && (
        <HistoryView
          versions={versions}
          current={definition.version}
          href={(number) => definitionHref(kind, slug, { version: number === latest ? null : number })}
          onOpen={(event, href) => go(event, href)}
          load={(number) => getDefinition(kind, slug, number).then((found) => found.document)}
        />
      )}
    </article>
  )
}

/** The selected step's wiring; with nothing selected, the workflow's description, inputs, budget and skills. */
function StepPanel({
  document,
  selected,
  onSelect,
  skillLabel,
  agentText,
  onOpenSkill,
  focusPanelRef,
  triggerNote,
}: {
  document: WorkflowDoc
  selected: string | null
  onSelect: (id: string | null) => void
  skillLabel: (slug: string) => string
  agentText: (slug: string) => string | null // what the agent skill may do, when its summary is loaded
  onOpenSkill: (slug: string) => void
  focusPanelRef: RefObject<boolean>
  triggerNote: ReactNode // what the trigger last did, when this version's trigger is the live one
}) {
  // A choice made in the panel replaces the panel: put focus on its new heading rather than losing it to the page.
  const panel = useRef<HTMLElement>(null)
  useEffect(() => {
    if (!focusPanelRef.current) return
    focusPanelRef.current = false
    panel.current?.focus()
  }, [selected, focusPanelRef])
  const choose = (id: string | null) => {
    focusPanelRef.current = true
    onSelect(id)
  }
  const skillLink = (skill: string) => (
    <a href={definitionHref('skill', skill)} onClick={(event) => followLink(event, () => onOpenSkill(skill))}>
      {skillLabel(skill)}
    </a>
  )
  const step = selected ? allSteps(document).find((candidate) => candidate.id === selected) : undefined
  if (!step) {
    const skillSlugs = [...new Set(allSteps(document).flatMap((s) => skillOf(s) ?? []))]
    return (
      <aside className="step-panel panel" aria-label="Workflow details" tabIndex={-1} ref={panel}>
        {document.description && <p>{document.description}</p>}
        <h3>Inputs</h3>
        {document.inputs?.length ? (
          <ul className="plain-list">
            {document.inputs.map((input) => (
              <li key={input.name}>
                <code>{input.name}</code>: {input.type}
                {input.required === false ? ' (optional)' : ''}
                {input.description && <span className="muted"> · {input.description}</span>}
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">None</p>
        )}
        <p>Token budget: {(document.limits?.token_budget ?? 100000).toLocaleString('en-US')}</p>
        <p>{triggerText(document.trigger)}</p>
        {triggerNote}
        {skillSlugs.length > 0 && (
          <>
            <h3>Skills</h3>
            <ul className="plain-list">
              {skillSlugs.map((skill) => (
                <li key={skill}>{skillLink(skill)}</li>
              ))}
            </ul>
          </>
        )}
        <p className="muted small">Select a step in the graph to see how it is wired.</p>
      </aside>
    )
  }
  const loop = step.type === 'for_each' ? parseReference(step.items) : null
  return (
    <aside className="step-panel panel" aria-label={`Step ${step.id}`} tabIndex={-1} ref={panel}>
      <h3>
        <code>{step.id}</code> <span className="muted">{KIND_TEXT[step.type] ?? step.type}</span>
      </h3>
      {step.type === 'tool' && (
        <p>
          Tool <code>{step.tool}</code>
        </p>
      )}
      {step.type === 'skill' && step.skill && (
        <p>
          Skill {skillLink(step.skill)}
        </p>
      )}
      {step.type === 'agent' && step.skill && (
        <>
          <p>
            Agent running skill {skillLink(step.skill)}
          </p>
          {agentText(step.skill) && <p className="muted small">It {agentText(step.skill)}.</p>}
        </>
      )}
      {step.when && <p className="step-panel-when">{conditionText(step.when)}</p>}
      {step.type === 'for_each' && (
        <p>
          Runs {step.steps?.length ?? 0} sub-step{step.steps?.length === 1 ? '' : 's'} once per item of{' '}
          {loop?.root === 'steps' ? (
            <button type="button" className="link-button" onClick={() => choose(loop.stepId)}>
              {referenceText(loop)}
            </button>
          ) : (
            <code>{step.items}</code>
          )}
          , up to {step.max_items ?? 50}.
        </p>
      )}
      {step.input && Object.keys(step.input).length > 0 && (
        <>
          <h4>Inputs</h4>
          <table className="wiring">
            <tbody>
              {Object.entries(step.input).map(([name, value]) => {
                const reference = parseReference(value)
                return (
                  <tr key={name}>
                    <th scope="row">
                      <code>{name}</code>
                    </th>
                    <td aria-hidden="true">←</td>
                    <td>
                      {reference?.root === 'steps' ? (
                        <button type="button" className="link-button" onClick={() => choose(reference.stepId)}>
                          {referenceText(reference)}
                        </button>
                      ) : reference ? (
                        <span className="chip">{referenceText(reference)}</span>
                      ) : (
                        <code>{JSON.stringify(value)}</code>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </>
      )}
      <button type="button" className="link-button" onClick={() => choose(null)}>
        Clear selection
      </button>
    </aside>
  )
}

export function JsonView({ document }: { document: Record<string, unknown> }) {
  const text = JSON.stringify(document, null, 2)
  const [copied, setCopied] = useState(false)
  return (
    <div className="json-view">
      <button
        type="button"
        className="secondary"
        onClick={() => void navigator.clipboard?.writeText(text).then(() => setCopied(true))}
      >
        {copied ? 'Copied' : 'Copy JSON'}
      </button>
      <pre className="code-block" aria-label="Definition JSON">
        {text}
      </pre>
    </div>
  )
}

function RunsView({ slug, onOpenRun }: { slug: string; onOpenRun: (id: number) => void }) {
  const [runs, setRuns] = useState<WorkflowRunSummary[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let current = true
    listWorkflowRuns(slug)
      .then((list) => current && setRuns(list))
      .catch((failure) => current && setError(describeError(failure)))
    return () => {
      current = false
    }
  }, [slug])
  if (error) return <p className="banner banner-error" role="alert">Could not load runs: {error}</p>
  if (!runs) return <p className="muted">Loading runs…</p>
  if (runs.length === 0) return <p className="panel">No runs of this workflow yet.</p>
  return (
    <div className="table-wrap">
      {runs.length >= 20 && <p className="muted small">The newest {runs.length} runs.</p>}
      <table>
        <thead>
          <tr>
            <th scope="col">Run</th>
            <th scope="col">Version</th>
            <th scope="col">Input</th>
            <th scope="col">Status</th>
            <th scope="col">Queued</th>
            <th scope="col">Tokens</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => (
            <tr key={run.id}>
              <th scope="row">
                <a href={`/workflow-runs/${run.id}`} onClick={(event) => followLink(event, () => onOpenRun(run.id))}>
                  #{run.id}
                </a>
              </th>
              <td>v{run.workflow_version}</td>
              <td>
                <code>{JSON.stringify(run.input)}</code>
              </td>
              <td>{RUN_STATUS_TEXT[run.status]}</td>
              <td className="small">
                {formatDate(run.queued_at)}
                {queuedBy(run.trigger) && <div className="muted">{queuedBy(run.trigger)!.text}</div>}
              </td>
              <td>{run.tokens_used.toLocaleString('en-US')}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** Every saved version, newest first, each with what it changed from the one before it. */
export function HistoryView({
  versions,
  current,
  href,
  onOpen,
  load,
}: {
  versions: VersionSummary[]
  current: number
  href: (version: number) => string
  onOpen: (event: MouseEvent<HTMLAnchorElement>, href: string) => void
  load: (version: number) => Promise<Record<string, unknown>> // a version's document
}) {
  const [open, setOpen] = useState<number | null>(null)
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th scope="col">Version</th>
            <th scope="col">Saved</th>
            <th scope="col">Author</th>
            <th scope="col">Changes</th>
          </tr>
        </thead>
        <tbody>
          {versions.map((entry, index) => (
            <Fragment key={entry.version}>
            <tr>
              <th scope="row">
                <a
                  href={href(entry.version)}
                  aria-current={entry.version === current ? 'page' : undefined}
                  onClick={(event) => onOpen(event, href(entry.version))}
                >
                  v{entry.version}
                </a>
                {index === 0 && <span className="muted"> (latest)</span>}
                {entry.version === current && <span className="muted"> · shown</span>}
              </th>
              <td>{formatDate(entry.created_at)}</td>
              <td>{entry.author}</td>
              <td>
                {versions[index + 1] ? (
                  <button
                    type="button"
                    className="link-button"
                    aria-expanded={open === entry.version}
                    onClick={() => setOpen(open === entry.version ? null : entry.version)}
                  >
                    {open === entry.version ? 'Hide changes' : `Changes from v${versions[index + 1].version}`}
                  </button>
                ) : (
                  <span className="muted">First version</span>
                )}
              </td>
            </tr>
            {open === entry.version && (
              <tr>
                <td colSpan={4}>
                  <VersionChanges from={versions[index + 1].version} to={entry.version} load={load} />
                </td>
              </tr>
            )}
            </Fragment>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function VersionChanges({ from, to, load }: { from: number; to: number; load: (version: number) => Promise<Record<string, unknown>> }) {
  const [found, setFound] = useState<{ before: Record<string, unknown>; after: Record<string, unknown> } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const latestLoad = useRef(load) // a new function on every render of the page, for the same definition
  useEffect(() => {
    let current = true
    Promise.all([latestLoad.current(from), latestLoad.current(to)])
      .then(([before, after]) => current && setFound({ before, after }))
      .catch((failure) => current && setError(describeError(failure)))
    return () => {
      current = false
    }
  }, [from, to])
  if (error) return <p className="field-error" role="alert">Could not load the two versions: {error}</p>
  if (!found) return <p className="muted">Loading…</p>
  return <DocumentChanges before={found.before} after={found.after} />
}

function SkillOverview({
  document,
  usedBy,
  onOpenWorkflow,
}: {
  document: SkillDoc
  usedBy: string[] | null
  onOpenWorkflow: (slug: string) => void
}) {
  return (
    <div className="skill-overview">
      {document.description && <p>{document.description}</p>}
      <p>
        {TIER_TEXT[document.model_tier ?? 'strong']} · up to {(document.limits?.max_output_tokens ?? 8000).toLocaleString('en-US')}{' '}
        output tokens{document.allowed_tools?.length ? ' per turn' : ''}
      </p>
      {document.allowed_tools?.length ? (
        <p>
          An agent: it {agentLimitsText({ allowed_tools: document.allowed_tools, ...document.limits })}. Run it with an
          agent step.
        </p>
      ) : null}
      <section aria-labelledby="skill-instructions">
        <h3 id="skill-instructions">Instructions</h3>
        <div className="skill-instructions">{document.instructions}</div>
      </section>
      <div className="schema-columns">
        <section aria-labelledby="skill-input">
          <h3 id="skill-input">Input</h3>
          <SchemaFields schema={document.input_schema} />
        </section>
        <section aria-labelledby="skill-output">
          <h3 id="skill-output">Output</h3>
          <SchemaFields schema={document.output_schema} />
        </section>
      </div>
      <h3>Used by</h3>
      {usedBy?.length ? (
        <ul className="plain-list">
          {usedBy.map((workflow) => (
            <li key={workflow}>
              <a
                href={definitionHref('workflow', workflow)}
                onClick={(event) => followLink(event, () => onOpenWorkflow(workflow))}
              >
                {workflow}
              </a>
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted">No workflow uses this skill.</p>
      )}
    </div>
  )
}

/** One field per declared input; errors from the API land under the field they name. */
function RunPanel({
  slug,
  version,
  isLatest,
  document,
  skillLabel,
  onQueued,
  onOpenEditor,
}: {
  slug: string
  version: number
  isLatest: boolean
  document: WorkflowDoc
  skillLabel: (slug: string) => string
  onQueued: (runId: number) => void
  onOpenEditor: () => void
}) {
  const inputs = document.inputs ?? []
  const [values, setValues] = useState<Record<string, string | boolean>>({})
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})
  const [formErrors, setFormErrors] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const skillSlugs = [...new Set(allSteps(document).flatMap((s) => skillOf(s) ?? []))]

  function convert(input: WorkflowInputDoc, raw: string | boolean | undefined): { value?: unknown; error?: string } {
    if (input.type === 'boolean') return { value: raw === true }
    const text = typeof raw === 'string' ? raw.trim() : ''
    if (text === '') return input.required === false ? {} : { error: 'Required.' }
    if (input.type === 'integer') return /^-?\d+$/.test(text) ? { value: Number(text) } : { error: 'Enter a whole number.' }
    if (input.type === 'number') return Number.isFinite(Number(text)) ? { value: Number(text) } : { error: 'Enter a number.' }
    if (input.type === 'array' || input.type === 'object') {
      try {
        return { value: JSON.parse(text) }
      } catch {
        return { error: `Enter JSON (${input.type === 'array' ? 'a list in [ ]' : 'an object in { }'}).` }
      }
    }
    return { value: text }
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    const body: Record<string, unknown> = {}
    const errors: Record<string, string> = {}
    for (const input of inputs) {
      const { value, error } = convert(input, values[input.name])
      if (error) errors[input.name] = error
      else if (value !== undefined) body[input.name] = value
    }
    setFieldErrors(errors)
    setFormErrors([])
    if (Object.keys(errors).length > 0) return
    setBusy(true)
    try {
      onQueued((await startWorkflowRun(slug, body, version)).id)
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 422) {
        const names = new Set(inputs.map((input) => input.name))
        const onFields: Record<string, string> = {}
        const rest: string[] = []
        for (const error of failure.errors) {
          const { path, message } = splitError(error)
          const name = path?.startsWith('input.') ? path.slice('input.'.length) : null
          if (name !== null && names.has(name)) onFields[name] ??= message
          else rest.push(error)
        }
        setFieldErrors(onFields)
        setFormErrors(rest)
      } else if (failure instanceof ApiError && failure.errors.length > 0) {
        // 409: the version no longer fits its skills; name the steps rather than their positions
        setFormErrors(
          failure.errors.map((error) => {
            const { path, message } = splitError(error)
            return path ? `${describePath(document, path)}: ${message}` : message
          }),
        )
      } else {
        setFormErrors([`Could not queue the run: ${describeError(failure)}`])
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="panel run-panel" onSubmit={submit} aria-label="Run this workflow" noValidate>
      {inputs.length === 0 && <p className="muted">This workflow takes no input.</p>}
      <div className="run-fields">
        {inputs.map((input) => {
          const id = `run-input-${input.name}`
          const error = fieldErrors[input.name]
          const hint = [input.type, input.required === false ? 'optional' : 'required', input.description].filter(Boolean).join(' · ')
          return (
            <div className="field" key={input.name}>
              {input.type === 'boolean' ? (
                <label>
                  <input
                    id={id}
                    type="checkbox"
                    checked={values[input.name] === true}
                    onChange={(event) => setValues({ ...values, [input.name]: event.target.checked })}
                  />{' '}
                  {input.name}
                </label>
              ) : (
                <>
                  <label htmlFor={id}>{input.name}</label>
                  {input.type === 'array' || input.type === 'object' ? (
                    <textarea
                      id={id}
                      className="code-input"
                      rows={3}
                      value={String(values[input.name] ?? '')}
                      aria-invalid={error ? true : undefined}
                      aria-describedby={`${id}-hint${error ? ` ${id}-error` : ''}`}
                      onChange={(event) => setValues({ ...values, [input.name]: event.target.value })}
                    />
                  ) : (
                    <input
                      id={id}
                      inputMode={input.type === 'integer' || input.type === 'number' ? 'numeric' : undefined}
                      value={String(values[input.name] ?? '')}
                      aria-invalid={error ? true : undefined}
                      aria-describedby={`${id}-hint${error ? ` ${id}-error` : ''}`}
                      onChange={(event) => setValues({ ...values, [input.name]: event.target.value })}
                    />
                  )}
                </>
              )}
              <span className="muted small" id={`${id}-hint`}>
                {hint}
              </span>
              {error && (
                <p className="field-error" id={`${id}-error`}>
                  {error}
                </p>
              )}
            </div>
          )
        })}
      </div>
      {skillSlugs.length > 0 && (
        <p className="muted small">Uses {skillSlugs.map(skillLabel).join('; ')}.</p>
      )}
      {formErrors.length > 0 && (
        <div className="form-error" role="alert">
          <ul>
            {formErrors.map((message) => (
              <li key={message}>{message}</li>
            ))}
          </ul>
          <button type="button" className="link-button" onClick={onOpenEditor}>
            Open in editor
          </button>
        </div>
      )}
      <div className="form-actions">
        <button type="submit" disabled={busy}>
          {busy ? 'Queueing…' : isLatest ? 'Queue run' : `Queue a run of v${version}`}
        </button>
      </div>
    </form>
  )
}
