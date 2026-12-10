import { useEffect, useState, type MouseEvent } from 'react'

import {
  describeError,
  listDataQueries,
  listDefinitions,
  listHuntingQueries,
  type DataQuerySummary,
  type DefinitionKind,
  type DefinitionSummary,
  type HuntingQuerySummary,
} from '../api'
import { formatDate } from '../format'
import { dataQueryHref, definitionHref, followLink, huntingQueryHref } from '../routes'
import { HUNTING_PLATFORMS, TIER_TEXT } from './definitions'

/**
 * The team's library of skills, workflows, data queries and hunting queries (`/library?q=`): one table per kind, since what tells entries apart
 * differs by kind. Each name opens its latest version.
 */
export function LibraryPage({
  search = '',
  onQueryChange = () => {},
  onNavigate,
}: {
  search?: string
  onQueryChange?: (search: string) => void
  onNavigate: (href: string) => void
}) {
  const query = new URLSearchParams(search).get('q') ?? ''
  const archived = new URLSearchParams(search).has('archived') // the archived workflows and skills instead
  const [lists, setLists] = useState<{
    workflow: DefinitionSummary[]
    skill: DefinitionSummary[]
    query: DataQuerySummary[]
    hunting: HuntingQuerySummary[]
  } | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let current = true
    Promise.all([
      listDefinitions('workflow', { archived }),
      listDefinitions('skill', { archived }),
      archived ? [] : listDataQueries(), // only workflows and skills can be archived
      archived ? [] : listHuntingQueries(),
    ])
      .then(([workflow, skill, query, hunting]) => current && setLists({ workflow, skill, query, hunting }))
      .catch((failure) => current && setError(`Could not load the library: ${describeError(failure)}`))
    return () => {
      current = false
    }
  }, [archived])

  function filter(value: string) {
    const params = new URLSearchParams({ ...(archived && { archived: '1' }), ...(value && { q: value }) }).toString()
    onQueryChange(params ? `?${params}` : '')
  }

  const needle = query.trim().toLowerCase()
  const matches = (entry: DefinitionSummary) =>
    !needle || [entry.name, entry.slug, entry.description].some((text) => text.toLowerCase().includes(needle))
  const workflows = lists?.workflow.filter(matches) ?? []
  const skills = lists?.skill.filter(matches) ?? []
  const queries =
    lists?.query.filter((entry) => !needle || [entry.name, entry.description, entry.dataset].some((text) => text.toLowerCase().includes(needle))) ?? []
  const hunting =
    lists?.hunting.filter(
      (entry) =>
        !needle ||
        [entry.name, entry.description, entry.platform, HUNTING_PLATFORMS[entry.platform] ?? ''].some((text) =>
          text.toLowerCase().includes(needle),
        ),
    ) ?? []
  const total = lists ? lists.workflow.length + lists.skill.length + lists.query.length + lists.hunting.length : 0
  const shown = workflows.length + skills.length + queries.length + hunting.length
  const go = (event: MouseEvent<HTMLAnchorElement>, href: string) => followLink(event, () => onNavigate(href))

  return (
    <section className="page library-page">
      <div className="page-header page-header-row">
        <div>
          <h1>{archived ? 'Archived' : 'Library'}</h1>
          <p className="muted">
            {archived
              ? "Workflows and skills taken out of use. They can't be run, changed or used in a workflow until they are restored."
              : "The team's skills, workflows, data queries and hunting queries. Every save is a new version; earlier ones stay viewable and runnable."}
          </p>
        </div>
        {!archived && <div className="library-actions">
          <a className="button secondary" href="/library/assistant" onClick={(event) => go(event, '/library/assistant')}>
            Ask the assistant
          </a>
          <a className="button secondary" href="/library/new/workflow" onClick={(event) => go(event, '/library/new/workflow')}>
            New workflow
          </a>
          <a className="button secondary" href="/library/new/skill" onClick={(event) => go(event, '/library/new/skill')}>
            New skill
          </a>
          <a className="button secondary" href="/library/new/data-query" onClick={(event) => go(event, '/library/new/data-query')}>
            New data query
          </a>
          <a className="button secondary" href="/library/new/hunting-query" onClick={(event) => go(event, '/library/new/hunting-query')}>
            New hunting query
          </a>
        </div>}
      </div>
      <div className="field library-filter">
        <label htmlFor="library-filter">Filter</label>
        <input
          id="library-filter"
          type="search"
          value={query}
          placeholder="Name, slug, description, dataset or platform"
          onChange={(event) => filter(event.target.value)}
        />
        <a href={archived ? '/library' : '/library?archived=1'} onClick={(event) => go(event, archived ? '/library' : '/library?archived=1')}>
          {archived ? 'Back to the library' : 'Archived'}
        </a>
      </div>
      {error && (
        <p className="banner banner-error" role="alert">
          {error}
        </p>
      )}
      {!lists && !error && <p className="muted">Loading library…</p>}
      {lists && total === 0 && archived && <p className="panel">Nothing is archived.</p>}
      {lists && total === 0 && !archived && (
        <p className="panel">
          No skills or workflows yet. <code>uv run python -m app.cli seed-workflows</code> adds the built-in ones.
        </p>
      )}
      {lists && total > 0 && shown === 0 && (
        <p className="panel">
          Nothing matches “{query}”.{' '}
          <button type="button" className="link-button" onClick={() => filter('')}>
            Clear filter
          </button>
        </p>
      )}
      {workflows.length > 0 && (
        <DefinitionTable kind="workflow" title={`Workflows (${workflows.length})`} entries={workflows} onOpen={go} />
      )}
      {skills.length > 0 && <DefinitionTable kind="skill" title={`Skills (${skills.length})`} entries={skills} onOpen={go} />}
      {queries.length > 0 && <QueryTable entries={queries} onOpen={go} />}
      {hunting.length > 0 && <HuntingQueryTable entries={hunting} onOpen={go} />}
    </section>
  )
}

function DefinitionTable({
  kind,
  title,
  entries,
  onOpen,
}: {
  kind: DefinitionKind
  title: string
  entries: DefinitionSummary[]
  onOpen: (event: MouseEvent<HTMLAnchorElement>, href: string) => void
}) {
  return (
    <section className="library-section" aria-labelledby={`library-${kind}s`}>
      <h2 id={`library-${kind}s`}>{title}</h2>
      <div className="table-wrap">
        <table className="library-table">
          <thead>
            <tr>
              <th scope="col">Name</th>
              {kind === 'workflow' ? (
                <>
                  <th scope="col">Inputs</th>
                  <th scope="col">Steps</th>
                </>
              ) : (
                <>
                  <th scope="col">Tier</th>
                  <th scope="col">Used by</th>
                </>
              )}
              <th scope="col">Latest</th>
              <th scope="col">Updated</th>
            </tr>
          </thead>
          <tbody>
            {entries.map((entry) => {
              const href = definitionHref(kind, entry.slug)
              return (
                <tr key={entry.slug}>
                  <th scope="row" className="library-name">
                    <a href={href} onClick={(event) => onOpen(event, href)}>
                      {entry.name}
                    </a>
                    <code className="muted">{entry.slug}</code>
                    {entry.description && <span className="library-description muted">{entry.description}</span>}
                  </th>
                  {kind === 'workflow' ? (
                    <>
                      <td className="library-optional">
                        {entry.inputs?.length ? entry.inputs.map((input) => `${input.name}: ${input.type}`).join(', ') : 'None'}
                      </td>
                      <td className="library-optional">
                        {entry.steps}
                        {entry.loops ? ` · ${entry.loops} loop${entry.loops === 1 ? '' : 's'}` : ''}
                      </td>
                    </>
                  ) : (
                    <>
                      <td className="library-optional">
                        {entry.model_tier ? TIER_TEXT[entry.model_tier] : ''}
                        {entry.allowed_tools?.length ? <span className="muted"> · agent</span> : null}
                      </td>
                      <td className="library-optional">
                        {entry.used_by?.length
                          ? entry.used_by.map((slug, index) => (
                              <span key={slug}>
                                {index > 0 && ', '}
                                <a
                                  href={definitionHref('workflow', slug)}
                                  onClick={(event) => onOpen(event, definitionHref('workflow', slug))}
                                >
                                  {slug}
                                </a>
                              </span>
                            ))
                          : 'None'}
                      </td>
                    </>
                  )}
                  <td>v{entry.latest_version}</td>
                  <td className="small">
                    {formatDate(entry.updated_at)} · {entry.author}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

/** Saved data queries: read-only queries over the platform's datasets, each a tool under its name. */
function QueryTable({
  entries,
  onOpen,
}: {
  entries: DataQuerySummary[]
  onOpen: (event: MouseEvent<HTMLAnchorElement>, href: string) => void
}) {
  return (
    <section className="library-section" aria-labelledby="library-data-queries">
      <h2 id="library-data-queries">Data queries ({entries.length})</h2>
      <div className="table-wrap">
        <table className="library-table">
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Dataset</th>
              <th scope="col">Latest</th>
              <th scope="col">Updated</th>
            </tr>
          </thead>
          <tbody>
            {entries.map((entry) => {
              const href = dataQueryHref(entry.name)
              return (
                <tr key={entry.name}>
                  <th scope="row" className="library-name">
                    <a href={href} onClick={(event) => onOpen(event, href)}>
                      <code>{entry.name}</code>
                    </a>
                    {entry.hidden_by_built_in_tool && <span className="warning">Hidden by a built-in tool</span>}
                    {entry.description && <span className="library-description muted">{entry.description}</span>}
                  </th>
                  <td className="library-optional">
                    <code>{entry.dataset}</code>
                  </td>
                  <td>v{entry.latest_version}</td>
                  <td className="small">
                    {formatDate(entry.updated_at)} · {entry.author}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

/** Saved hunting queries: KQL or XQL approved to run against the live tenant from a workflow's fixed step. */
function HuntingQueryTable({
  entries,
  onOpen,
}: {
  entries: HuntingQuerySummary[]
  onOpen: (event: MouseEvent<HTMLAnchorElement>, href: string) => void
}) {
  return (
    <section className="library-section" aria-labelledby="library-hunting-queries">
      <h2 id="library-hunting-queries">Hunting queries ({entries.length})</h2>
      <div className="table-wrap">
        <table className="library-table">
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Platform</th>
              <th scope="col">Latest</th>
              <th scope="col">Updated</th>
            </tr>
          </thead>
          <tbody>
            {entries.map((entry) => {
              const href = huntingQueryHref(entry.name)
              return (
                <tr key={entry.name}>
                  <th scope="row" className="library-name">
                    <a href={href} onClick={(event) => onOpen(event, href)}>
                      <code>{entry.name}</code>
                    </a>
                    {entry.hidden_by_built_in_tool && <span className="warning">Hidden by a built-in tool</span>}
                    {entry.description && <span className="library-description muted">{entry.description}</span>}
                  </th>
                  <td className="library-optional">{HUNTING_PLATFORMS[entry.platform] ?? entry.platform}</td>
                  <td>v{entry.latest_version}</td>
                  <td className="small">
                    {formatDate(entry.updated_at)} · {entry.author}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}
