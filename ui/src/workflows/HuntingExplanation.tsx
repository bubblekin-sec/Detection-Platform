import type { MouseEvent } from 'react'

import type { HuntingExplanation as Explanation } from '../api'
import { definitionHref, followLink } from '../routes'

/**
 * What a hunting query sends to the live tenant, reads and may return, as the platform describes it from the checked
 * document (the validate route): the exact text first, then what is wrong with it, then its inputs, what it reads,
 * its bounds, who calls it, and what running any hunting query means. Nothing here re-implements a check.
 * `foldText` puts the text sent in a closed `<details>` where the query is already on screen beside it (the editor).
 */
export function HuntingExplanation({
  explanation,
  onNavigate,
  foldText = false,
  skipLastNotice = false,
}: {
  explanation: Explanation
  onNavigate: (href: string) => void
  foldText?: boolean
  skipLastNotice?: boolean // the editor already shows the last notice (a change of inputs) first
}) {
  const { inputs, tables, columns, warnings, used_by: usedBy } = explanation
  const open = (event: MouseEvent<HTMLAnchorElement>, href: string) => followLink(event, () => onNavigate(href))
  const callers = [
    ...usedBy.workflows.map((slug) => ({ slug, kind: 'workflow' as const })),
    ...usedBy.skills.map((slug) => ({ slug, kind: 'skill' as const })),
  ]
  const caption = inputs.length
    ? 'Exactly what the platform receives: each <name> is replaced by its value, written as a literal, on every call; the last line is the row cap.'
    : 'Exactly what the platform receives; the last line is the row cap.'
  const text = <pre className="code-block hunting-sent">{explanation.sent}</pre>
  return (
    <div className="hunting-explanation">
      {foldText ? (
        <details>
          <summary>Text sent: your query, with {inputs.length ? 'the input lines ahead and ' : ''}the row cap after</summary>
          <p className="muted small">{caption}</p>
          {text}
        </details>
      ) : (
        <>
          <p className="muted small">{caption}</p>
          {text}
        </>
      )}
      {warnings.length > 0 && (
        <div className="warning hunting-warnings">
          <p>
            {warnings.length} thing{warnings.length === 1 ? '' : 's'} to check in the text:
          </p>
          <ul className="plain-list">
            {warnings.map((warning, index) => (
              <li key={index}>{warning.replace(/^query: /, '')}</li>
            ))}
          </ul>
        </div>
      )}
      <dl className="draft-approval-facts">
        <dt>Inputs</dt>
        <dd>
          {inputs.length === 0 ? (
            'None: the text is sent as it is.'
          ) : (
            <ul className="plain-list draft-approval-tools">
              {inputs.map((input) => (
                <li key={input.name}>
                  <code>{input.name}</code> <span className="muted">{input.type}</span>
                  {input.description && ` ${input.description}`} · {input.constraints}.{' '}
                  <span className="muted">Written as {input.literal}.</span>
                </li>
              ))}
            </ul>
          )}
        </dd>
        <dt>Reads</dt>
        <dd>
          <ul className="plain-list draft-approval-tools">
            {tables.map((table) => (
              <li key={table.name}>
                <code>{table.name}</code>
                {table.collected === false && (
                  <span className="warning"> Not collected here (not in TELEMETRY_TABLES): may return nothing.</span>
                )}
              </li>
            ))}
          </ul>
          {columns.length > 0 && (
            <span className="muted">
              Columns:{' '}
              {columns.map((column, index) => (
                <span key={column}>
                  {index > 0 && ', '}
                  <code>{column}</code>
                </span>
              ))}
            </span>
          )}
        </dd>
        <dt>Time range</dt>
        <dd>Last {explanation.lookback_hours} h, sent as the query's time range (the text needs no time filter of its own).</dd>
        <dt>Rows</dt>
        <dd>
          {explanation.rows} Stops after {explanation.timeout_seconds} s.
          {explanation.limit !== null && ` Its own limit: ${explanation.limit}; platform cap: ${explanation.row_cap}.`}
        </dd>
        <dt>Who calls it</dt>
        <dd>
          Only a workflow's fixed step; agents can't call it.{' '}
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
        <dt>Running it</dt>
        <dd>
          <ul className="plain-list draft-approval-tools">
            {(skipLastNotice ? explanation.notices.slice(0, -1) : explanation.notices).map((notice, index) => (
              <li key={index}>{notice}</li>
            ))}
          </ul>
        </dd>
      </dl>
    </div>
  )
}
