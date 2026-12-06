import type { MouseEvent } from 'react'

import type { DataQueryExplanation } from '../api'
import { definitionHref, followLink } from '../routes'
import type { SchemaDoc } from './definitions'
import { SchemaFields } from './SchemaList'

/**
 * What a data query reads, returns and may do, as the platform describes it from the checked document (the validate
 * route): nothing here re-implements the compiler. The editor shows it beside the JSON as "What saving approves";
 * a saved query's page shows it for the version on screen.
 */
export function QueryExplanation({
  name,
  explanation,
  onNavigate,
}: {
  name: string
  explanation: DataQueryExplanation
  onNavigate: (href: string) => void
}) {
  const { reads, profile, columns, used_by: usedBy } = explanation
  const untrustedReturned = reads.filter((read) => read.untrusted && read.returned)
  const open = (event: MouseEvent<HTMLAnchorElement>, href: string) => followLink(event, () => onNavigate(href))
  const callers = [
    ...usedBy.workflows.map((slug) => ({ slug, kind: 'workflow' as const })),
    ...usedBy.skills.map((slug) => ({ slug, kind: 'skill' as const })),
  ]
  return (
    <dl className="draft-approval-facts">
      <dt>Dataset</dt>
      <dd>
        <code>{explanation.dataset.name}</code>: {explanation.dataset.description}
      </dd>
      <dt>Never reads</dt>
      <dd>Article text. No dataset contains it.</dd>
      <dt>Fields read ({reads.length})</dt>
      <dd>
        {untrustedReturned.length > 0 && (
          <p className="warning query-untrusted-summary">
            Returns {untrustedReturned.length} untrusted field{untrustedReturned.length === 1 ? '' : 's'}:{' '}
            {untrustedReturned.map((read) => read.field).join(', ')}.
          </p>
        )}
        <ul className="plain-list draft-approval-tools">
          {reads.map((read) => (
            <li key={read.field}>
              <code>{read.field}</code> <span className="muted">{read.type}</span> {read.description}
              {read.untrusted &&
                (read.returned ? (
                  <span className="warning">
                    {' '}
                    Untrusted: fetched from the internet, or written by a model from it, and returned in the rows. An agent
                    reading the result reads text an article's author controlled.
                  </span>
                ) : (
                  <span className="muted"> Untrusted, used only to filter or order; not returned.</span>
                ))}
              {read.profile && profile && (
                <span className="muted">
                  {' '}
                  Relative to profile <code>{profile.slug}</code>, now version {profile.version}
                  {profile.priority_threshold !== null && ` (threshold ${profile.priority_threshold})`}. A new profile
                  version changes these numbers without changing this query.
                </span>
              )}
            </li>
          ))}
        </ul>
      </dd>
      <dt>Filters</dt>
      <dd>
        {explanation.no_filters !== null ? (
          explanation.no_filters
        ) : (
          <ul className="plain-list draft-approval-tools">
            {explanation.filters.map((filter, index) => (
              <li key={index}>{filter}</li>
            ))}
          </ul>
        )}
      </dd>
      <dt>Inputs</dt>
      <dd>
        {Object.keys((explanation.input_schema as SchemaDoc).properties ?? {}).length === 0 ? (
          'None.'
        ) : (
          <SchemaFields schema={explanation.input_schema as SchemaDoc} />
        )}
      </dd>
      <dt>Returns</dt>
      <dd>
        {explanation.shape}
        <ul className="plain-list draft-approval-tools">
          {columns.map((column) => (
            <li key={column.name}>
              <code>{column.name}</code> <span className="muted">{column.type}</span>
              {column.nullable && <span className="muted"> · may be empty</span>} · {column.source}
            </li>
          ))}
        </ul>
        {explanation.order && <span className="muted">{explanation.order}</span>}
      </dd>
      <dt>Limits</dt>
      <dd>
        {explanation.rows} Stops after {explanation.timeout_seconds} s.
      </dd>
      <dt>Runs as</dt>
      <dd>
        Read-only, as the database role <code>{explanation.role}</code>, which can read only the columns the datasets
        name.
      </dd>
      <dt>Who calls it</dt>
      <dd>
        Any workflow's tool step, and any agent skill that lists <code>{name}</code>, with inputs the agent chooses.{' '}
        {callers.length === 0 ? (
          'None does yet.'
        ) : (
          <>
            Now:{' '}
            {callers.map((caller, index) => {
              const href = definitionHref(caller.kind, caller.slug)
              return (
                <span key={`${caller.kind}/${caller.slug}`}>
                  {index > 0 && ', '}
                  <a href={href} onClick={(event) => open(event, href)}>
                    {caller.slug}
                  </a>{' '}
                  <span className="muted">({caller.kind})</span>
                </span>
              )
            })}
            .
          </>
        )}
      </dd>
    </dl>
  )
}
