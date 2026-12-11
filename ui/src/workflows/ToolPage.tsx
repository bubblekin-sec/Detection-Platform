import { useEffect, useRef, useState, type MouseEvent } from 'react'

import { ApiError, describeError, getTool, type ToolDetail } from '../api'
import { definitionHref, followLink } from '../routes'
import { accessWords, callersLabel, callersText, toolHref } from './access'
import type { SchemaDoc } from './definitions'
import { SchemaFields } from './SchemaList'
import { inlined, type JsonSchema } from './schemaFields'

/**
 * A tool built into the platform (`/library/tools/:name`): what it touches, who may call it, what it takes and
 * returns, and which workflows and agent skills use it. A saved data or hunting query has its own page, so its name
 * redirects there.
 */
export function ToolPage({
  name,
  onNavigate,
  onRedirect,
}: {
  name: string
  onNavigate: (href: string) => void
  onRedirect: (href: string) => void
}) {
  const [tool, setTool] = useState<ToolDetail | null>(null)
  const [error, setError] = useState<string | null>(null)

  // The latest callback, without reloading when the parent re-renders.
  const redirect = useRef(onRedirect)
  useEffect(() => {
    redirect.current = onRedirect
  })

  useEffect(() => {
    let current = true
    getTool(name)
      .then((found) => {
        if (!current) return
        if (found.kind && found.kind !== 'code') redirect.current(toolHref(found))
        else setTool(found)
      })
      .catch((failure) => {
        if (!current) return
        setError(failure instanceof ApiError && failure.status === 404 ? `No tool is named ${name}.` : `Could not load the tool: ${describeError(failure)}`)
      })
    return () => {
      current = false
    }
  }, [name])

  const go = (event: MouseEvent<HTMLAnchorElement>, href: string) => followLink(event, () => onNavigate(href))
  const back = (
    <a className="back-link" href="/library" onClick={(event) => go(event, '/library')}>
      ← Library
    </a>
  )
  if (!tool) {
    return (
      <article className="page">
        {back}
        <h1>
          <code>{name}</code>
        </h1>
        {error ? (
          <p className="banner banner-error" role="alert">
            {error}
          </p>
        ) : (
          <p className="muted">Loading…</p>
        )}
      </article>
    )
  }
  const access = accessWords(tool.access)
  const schema = (value: Record<string, unknown>) => inlined(value as JsonSchema, value as JsonSchema) as SchemaDoc
  const links = (kind: 'workflow' | 'skill', slugs: string[]) => (
    <ul className="plain-list">
      {slugs.map((slug) => (
        <li key={slug}>
          <a href={definitionHref(kind, slug)} onClick={(event) => go(event, definitionHref(kind, slug))}>
            {slug}
          </a>
        </li>
      ))}
    </ul>
  )
  return (
    <article className="page tool-page">
      {back}
      <header className="page-header">
        <h1>
          <code>{tool.name}</code>
        </h1>
        <p className="muted">
          {[tool.assistant ? "The library assistant's tool" : 'Built-in tool', access?.label, callersLabel(tool.for_agents)].filter(Boolean).join(' · ')}
        </p>
      </header>
      {tool.description && <p>{tool.description}</p>}
      <dl className="tool-facts">
        {access && (
          <>
            <dt>What it touches</dt>
            <dd>
              {access.label}. {access.sentence}
            </dd>
          </>
        )}
        <dt>Who may call it</dt>
        <dd>{callersText(tool.for_agents)}</dd>
        <dt>Version</dt>
        <dd>Built into the platform; it changes with a platform release, and runs use the current one.</dd>
      </dl>
      <div className="schema-columns">
        <section aria-labelledby="tool-input">
          <h3 id="tool-input">Input</h3>
          <SchemaFields schema={schema(tool.input_schema)} />
        </section>
        <section aria-labelledby="tool-output">
          <h3 id="tool-output">Output</h3>
          <SchemaFields schema={schema(tool.output_schema)} />
        </section>
      </div>
      <section aria-labelledby="tool-used-by">
        <h3 id="tool-used-by">Used by</h3>
        {tool.workflows.length === 0 && tool.skills.length === 0 ? (
          <p className="muted">No workflow or agent uses it.</p>
        ) : (
          <>
            {tool.workflows.length > 0 && (
              <>
                <h4>Workflows</h4>
                {links('workflow', tool.workflows)}
              </>
            )}
            {tool.skills.length > 0 && (
              <>
                <h4>Agent skills</h4>
                {links('skill', tool.skills)}
              </>
            )}
          </>
        )}
      </section>
    </article>
  )
}
