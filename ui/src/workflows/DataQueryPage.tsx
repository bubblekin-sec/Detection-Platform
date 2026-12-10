import { useEffect, useRef, useState, type MouseEvent } from 'react'

import {
  ApiError,
  checkDataQuery,
  describeError,
  getDataQuery,
  listDataQueryVersions,
  type DataQueryExplanation,
  type DataQueryVersion,
  type VersionSummary,
} from '../api'
import { formatDate } from '../format'
import { dataQueryHref, followLink } from '../routes'
import { HistoryView, JsonView } from './DefinitionPage'
import type { Notice } from './definitions'
import { QueryExplanation } from './QueryExplanation'

const VIEWS = [
  { id: 'overview', label: 'Overview' },
  { id: 'json', label: 'JSON' },
  { id: 'history', label: 'History' },
] as const
type View = (typeof VIEWS)[number]['id']

function parseDataQueryView(search: string): View {
  const view = new URLSearchParams(search).get('view')
  return VIEWS.find((candidate) => candidate.id === view)?.id ?? 'overview'
}

/**
 * One saved data query (`/library/data-queries/:name[/versions/:n]?view=`): what it reads and returns, as the
 * platform explains it; its JSON; its versions. Saving it from the editor makes the next version, which every caller
 * gets from its next call.
 */
export function DataQueryPage({
  name,
  version,
  search,
  notice,
  onNavigate,
}: {
  name: string
  version: number | null
  search: string
  notice?: Notice | null
  onNavigate: (href: string, options?: { keepScroll?: boolean }) => void
}) {
  const view = parseDataQueryView(search)
  const [query, setQuery] = useState<DataQueryVersion | null | undefined>(undefined)
  const [versions, setVersions] = useState<VersionSummary[]>([])
  const [error, setError] = useState<string | null>(null)
  const [explanation, setExplanation] = useState<DataQueryExplanation | null>(null)
  const [problems, setProblems] = useState<string[] | null>(null)
  const [explainError, setExplainError] = useState<string | null>(null)
  const noticeRef = useRef<HTMLParagraphElement>(null)

  useEffect(() => {
    let current = true // the page remounts for another query or version (App keys it)
    Promise.all([getDataQuery(name, version ?? undefined), listDataQueryVersions(name)])
      .then(([found, all]) => {
        if (!current) return
        setQuery(found)
        setVersions(all)
        if (found.hidden_by_built_in_tool) return // the check would only repeat that the name is taken
        checkDataQuery(name, found.document)
          .then((checked) => current && setExplanation(checked.explanation))
          .catch((failure) => {
            if (!current) return
            if (failure instanceof ApiError && failure.status === 422) setProblems(failure.errors)
            else setExplainError(describeError(failure))
          })
      })
      .catch((failure) => {
        if (!current) return
        setQuery(null)
        setError(describeError(failure))
      })
    return () => {
      current = false
    }
  }, [name, version])

  useEffect(() => {
    if (notice && query) noticeRef.current?.focus()
  }, [notice, query])

  const go = (event: MouseEvent<HTMLAnchorElement>, href: string, keepScroll = false) =>
    followLink(event, () => onNavigate(href, { keepScroll }))
  const library = (
    <a className="back-link" href="/library" onClick={(event) => go(event, '/library')}>
      ← Library
    </a>
  )

  if (query === undefined) {
    return (
      <article className="page">
        {library}
        <p className="muted">Loading {name}…</p>
      </article>
    )
  }
  if (query === null) {
    return (
      <article className="page">
        {library}
        <h1>{name}</h1>
        <p className="banner banner-error" role="alert">
          {error}
        </p>
      </article>
    )
  }

  const latest = versions[0]?.version ?? query.version
  const isLatest = query.version === latest
  const shown = isLatest ? null : query.version
  const editHref = `${dataQueryHref(name)}/edit${isLatest ? '' : `?from=${query.version}`}`
  const viewHref = (id: View) => dataQueryHref(name, { version: shown, view: id === 'overview' ? undefined : id })
  const description = typeof query.document.description === 'string' ? query.document.description : ''
  const dataset = typeof query.document.dataset === 'string' ? query.document.dataset : ''

  return (
    <article className="page definition-page">
      {library}
      <header className="coverage-header">
        <div>
          <h1>
            <code>{name}</code>
          </h1>
          {description && <p>{description}</p>}
          <p className="muted small">
            Data query · dataset <code>{dataset}</code> · v{query.version}
            {isLatest ? ' (latest)' : ''} · saved {formatDate(query.created_at)} by {query.author} ·{' '}
            <a href={viewHref('history')} onClick={(event) => go(event, viewHref('history'), true)}>
              {versions.length} version{versions.length === 1 ? '' : 's'}
            </a>
          </p>
        </div>
        <div className="coverage-actions">
          {query.hidden_by_built_in_tool ? (
            <span className="muted small">Can't be edited: saving under this name is refused.</span>
          ) : (
            <a className="button secondary" href={editHref} onClick={(event) => go(event, editHref)}>
              {isLatest ? 'Edit' : 'Edit from this version'}
            </a>
          )}
        </div>
      </header>

      {notice && (
        <p className={`banner banner-${notice.tone}`} role="status" tabIndex={-1} ref={noticeRef}>
          {notice.text}
        </p>
      )}
      {query.hidden_by_built_in_tool && (
        <p className="banner banner-error">
          A built-in tool named <code>{name}</code> was added after this query was saved. Workflows and agents that call{' '}
          <code>{name}</code> get the built-in tool; this query never runs. To keep it, copy its JSON into a new data query
          with another name.
        </p>
      )}
      {!isLatest && (
        <p className="banner banner-info">
          You're viewing version {query.version} of {latest}. Callers run the latest version.{' '}
          <a href={dataQueryHref(name)} onClick={(event) => go(event, dataQueryHref(name))}>
            Go to latest
          </a>
        </p>
      )}

      <nav className="tabs" aria-label="Views">
        {VIEWS.map((candidate) => (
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

      {view === 'overview' && (
        <section className="panel draft-approval" aria-labelledby="query-explanation-heading">
          <h2 id="query-explanation-heading">What it reads and returns</h2>
          {query.hidden_by_built_in_tool ? (
            <p className="muted">Not explained: this query never runs while the built-in tool has its name.</p>
          ) : explanation ? (
            <QueryExplanation name={name} explanation={explanation} onNavigate={onNavigate} />
          ) : problems ? (
            <>
              <p className="warning">This version no longer passes the platform's checks, so it can't be served:</p>
              <ul>
                {problems.map((problem, index) => (
                  <li key={index}>{problem}</li>
                ))}
              </ul>
            </>
          ) : explainError ? (
            <p className="warning" role="alert">
              Couldn't get the explanation from the platform: {explainError}
            </p>
          ) : (
            <p className="muted">Loading…</p>
          )}
        </section>
      )}
      {view === 'json' && <JsonView document={query.document} />}
      {view === 'history' && (
        <HistoryView
          versions={versions}
          current={query.version}
          href={(number) => dataQueryHref(name, { version: number === latest ? null : number })}
          onOpen={(event, href) => go(event, href)}
          load={(number) => getDataQuery(name, number).then((found) => found.document)}
        />
      )}
    </article>
  )
}
