import { useEffect, useState, type MouseEvent } from 'react'

import {
  describeError,
  listDataQueries,
  listDefinitions,
  listHuntingQueries,
  listTools,
  type DataQuerySummary,
  type DefinitionKind,
  type DefinitionSummary,
  type HuntingQuerySummary,
  type ToolInfo,
} from '../api'
import { formatDate } from '../format'
import { dataQueryHref, definitionHref, followLink, huntingQueryHref } from '../routes'
import { accessWords, ACCESS_ORDER, callersLabel, firstSentence, toolHref, widestAccess } from './access'
import { HUNTING_PLATFORMS, TIER_TEXT } from './definitions'

/**
 * The team's library (`/library?q=`): workflows, agents, skills, built-in tools, data queries and hunting queries,
 * one table per kind, since what tells entries apart differs by kind. Each name opens its latest version.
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
  const [tools, setTools] = useState<ToolInfo[] | null>(null)
  const [toolsError, setToolsError] = useState<string | null>(null)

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
    // Loaded on their own: without them the rest of the library still lists, only what agents touch is unknown.
    if (!archived) {
      listTools()
        .then((list) => current && setTools(list))
        .catch((failure) => current && setToolsError(`Could not load the tools: ${describeError(failure)}`))
    }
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
  const agents = lists?.skill.filter((entry) => entry.allowed_tools?.length && matches(entry)) ?? []
  const skills = lists?.skill.filter((entry) => !entry.allowed_tools?.length && matches(entry)) ?? []
  const allTools = archived ? [] : (tools ?? []).filter((tool) => (tool.kind ?? 'code') === 'code')
  const toolMatches = (tool: ToolInfo) => !needle || [tool.name, tool.description].some((text) => text.toLowerCase().includes(needle))
  const builtIn = allTools.filter((tool) => !tool.assistant && toolMatches(tool))
  const assistantTools = allTools.filter((tool) => tool.assistant && toolMatches(tool))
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
  const shown = workflows.length + agents.length + skills.length + queries.length + hunting.length + builtIn.length + assistantTools.length
  const go = (event: MouseEvent<HTMLAnchorElement>, href: string) => followLink(event, () => onNavigate(href))

  return (
    <section className="page library-page">
      <div className="page-header page-header-row">
        <div>
          <h1>{archived ? 'Archived' : 'Library'}</h1>
          <p className="muted">
            {archived
              ? "Workflows and skills taken out of use. They can't be run, changed or used in a workflow until they are restored."
              : "The team's workflows, agents, skills, tools, data queries and hunting queries. Every save is a new version; earlier ones stay viewable and runnable."}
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
      {toolsError && lists && (
        <p className="banner banner-error" role="alert">
          {toolsError}
        </p>
      )}
      {workflows.length > 0 && (
        <DefinitionTable kind="workflow" title={`Workflows (${workflows.length})`} entries={workflows} onOpen={go} />
      )}
      {agents.length > 0 && <AgentTable entries={agents} tools={tools} onOpen={go} />}
      {skills.length > 0 && <DefinitionTable kind="skill" title={`Skills (${skills.length})`} entries={skills} onOpen={go} />}
      {lists && (builtIn.length > 0 || assistantTools.length > 0) && (
        <ToolTable entries={builtIn} assistant={assistantTools} filtered={needle !== ''} onOpen={go} />
      )}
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
                      <td className="library-optional">{entry.model_tier ? TIER_TEXT[entry.model_tier] : ''}</td>
                      <td className="library-optional">
                        <UsedBy entry={entry} onOpen={onOpen} />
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

type Open = (event: MouseEvent<HTMLAnchorElement>, href: string) => void

/** The workflows whose latest version calls a skill. */
function UsedBy({ entry, onOpen }: { entry: DefinitionSummary; onOpen: Open }) {
  if (!entry.used_by?.length) return <>None</>
  return (
    <>
      {entry.used_by.map((slug, index) => (
        <span key={slug}>
          {index > 0 && ', '}
          <a href={definitionHref('workflow', slug)} onClick={(event) => onOpen(event, definitionHref('workflow', slug))}>
            {slug}
          </a>
        </span>
      ))}
    </>
  )
}

/** Skills that list tools: a model that decides which of them to call, turn by turn. */
function AgentTable({ entries, tools, onOpen }: { entries: DefinitionSummary[]; tools: ToolInfo[] | null; onOpen: Open }) {
  return (
    <section className="library-section" aria-labelledby="library-agents">
      <h2 id="library-agents">Agents ({entries.length})</h2>
      <p className="muted small">Skills that may call tools: the model decides which, within the skill's limits.</p>
      <div className="table-wrap">
        <table className="library-table">
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Tier</th>
              <th scope="col">Tools</th>
              <th scope="col">Touches</th>
              <th scope="col">Used by</th>
              <th scope="col">Latest</th>
              <th scope="col">Updated</th>
            </tr>
          </thead>
          <tbody>
            {entries.map((entry) => {
              const href = definitionHref('skill', entry.slug)
              const names = entry.allowed_tools ?? []
              const widest = tools ? widestAccess(names, tools) : null
              return (
                <tr key={entry.slug}>
                  <th scope="row" className="library-name">
                    <a href={href} onClick={(event) => onOpen(event, href)}>
                      {entry.name}
                    </a>
                    <code className="muted">{entry.slug}</code>
                    {entry.description && <span className="library-description muted">{entry.description}</span>}
                  </th>
                  <td className="library-optional">{entry.model_tier ? TIER_TEXT[entry.model_tier] : ''}</td>
                  <td className="library-optional" title={names.join(', ')}>
                    {names.length}
                  </td>
                  <td className="library-optional">{accessWords(widest)?.label ?? ''}</td>
                  <td className="library-optional">
                    <UsedBy entry={entry} onOpen={onOpen} />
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

const rank = (tool: ToolInfo) => (tool.access && ACCESS_ORDER.includes(tool.access) ? ACCESS_ORDER.indexOf(tool.access) : ACCESS_ORDER.length)
const byReach = (a: ToolInfo, b: ToolInfo) =>
  rank(a) - rank(b) || a.name.localeCompare(b.name)

/** The tools built into the platform, by what they touch; the library assistant's own tucked away below. */
function ToolTable({ entries, assistant, filtered, onOpen }: { entries: ToolInfo[]; assistant: ToolInfo[]; filtered: boolean; onOpen: Open }) {
  const rows = (tools: ToolInfo[]) =>
    [...tools].sort(byReach).map((tool) => {
      const href = toolHref(tool)
      return (
        <tr key={tool.name}>
          <th scope="row" className="library-name">
            <a href={href} onClick={(event) => onOpen(event, href)}>
              <code>{tool.name}</code>
            </a>
            {tool.description && <span className="library-description muted">{firstSentence(tool.description)}</span>}
          </th>
          <td className="library-optional">{accessWords(tool.access)?.label ?? ''}</td>
          <td className="library-optional">{callersLabel(tool.for_agents)}</td>
        </tr>
      )
    })
  const head = (
    <thead>
      <tr>
        <th scope="col">Name</th>
        <th scope="col">Touches</th>
        <th scope="col">Called by</th>
      </tr>
    </thead>
  )
  return (
    <section className="library-section" aria-labelledby="library-tools">
      <h2 id="library-tools">Tools ({entries.length})</h2>
      <p className="muted small">
        Built into the platform; runs always use the current one. Saved data and hunting queries are tools too, listed under their own headings.
      </p>
      {entries.length > 0 && (
        <div className="table-wrap">
          <table className="library-table">
            {head}
            <tbody>{rows(entries)}</tbody>
          </table>
        </div>
      )}
      {assistant.length > 0 && (
        <details key={filtered ? 'filtered' : 'all'} open={filtered}>
          <summary>The library assistant's tools ({assistant.length})</summary>
          <div className="table-wrap">
            <table className="library-table">
              {head}
              <tbody>{rows(assistant)}</tbody>
            </table>
          </div>
        </details>
      )}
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
      <p className="muted small">Each reads this platform's datasets, read-only. Steps and agents may call them.</p>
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
      <p className="muted small">Each sends its query to the security platform tenant. Only a workflow's fixed step runs them.</p>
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
