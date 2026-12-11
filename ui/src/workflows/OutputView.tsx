import { Fragment, useState, type ReactNode } from 'react'

import { formatDate, formatNumber } from '../format'

/**
 * Any workflow output, rendered by its shape (a run's result, or one step's output): an object is a section per key in
 * its own order, long strings are prose, short-string lists and ATT&CK ids are chips, arrays of flat objects are
 * tables, runs of short values are a facts list. Everything is a text node: values come from articles and models,
 * so nothing is HTML, markdown or a link, however it looks.
 */

const ACRONYMS: Record<string, string> = {
  ioc: 'IOC', iocs: 'IOCs', ip: 'IP', ips: 'IPs', url: 'URL', urls: 'URLs', id: 'ID', ids: 'IDs', kql: 'KQL',
  xql: 'XQL', sha256: 'SHA-256', sha1: 'SHA-1', md5: 'MD5', cve: 'CVE', attack: 'ATT&CK', soc: 'SOC',
}
const TECHNIQUE = /^T\d{4}(\.\d{3})?$/
// A whole timestamp, nothing before or after it: a range or a sentence that starts with one stays as written.
const ISO_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})?$/
const LONG = 120 // characters: longer strings are prose
const CHIP = 40 // characters: lists of strings this short are chips
const ROWS = 50 // table rows shown before "Show all"
const DEPTH = 3 // deeper values are shown as JSON
const CLIP = 2000 // characters of a long string shown before "Show all" (an article's text, say)

/** `analyst_actions` → "Analyst actions", `iocs` → "IOCs". */
function humanize(key: string): string {
  const words = key.split(/[_\s]+/).filter(Boolean)
  return words
    .map((word, index) => {
      const known = ACRONYMS[word.toLowerCase()]
      if (known) return known
      return index === 0 ? word.charAt(0).toUpperCase() + word.slice(1) : word.toLowerCase()
    })
    .join(' ')
}

type Scalar = string | number | boolean | null

function isScalar(value: unknown): value is Scalar {
  return value === null || ['string', 'number', 'boolean'].includes(typeof value)
}
function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}
function isShort(value: unknown): boolean {
  return isScalar(value) && !(typeof value === 'string' && (value.length > LONG || /[.!?]\s+\S/.test(value)))
}
const isFlat = (value: unknown) => isRecord(value) && Object.values(value).every(isScalar)

/** A value-like string (an indicator, a hash, a path) shown as code that wraps anywhere; a sentence as text. */
function looksLikeValue(text: string): boolean {
  return !text.includes(' ') || /^[a-z]+:\/\//i.test(text)
}

/** Prose that wraps, clipped past CLIP characters until asked. */
function Prose({ text, block = false }: { text: string; block?: boolean }) {
  const [all, setAll] = useState(false)
  const clipped = !all && text.length > CLIP
  const shown = clipped ? `${text.slice(0, CLIP)}…` : text
  const more = clipped && (
    <>
      {' '}
      <button type="button" className="link-button small" onClick={() => setAll(true)}>
        Show all {formatNumber(text.length)} characters
      </button>
    </>
  )
  return block ? (
    <p className="output-prose">
      {shown}
      {more}
    </p>
  ) : (
    <span className="output-prose">
      {shown}
      {more}
    </span>
  )
}

/** Only a timestamp that is a real time is shown as one (a model may write "2026-13-01T00:00Z"). */
function isTime(value: string): boolean {
  return ISO_TIME.test(value) && !Number.isNaN(Date.parse(value))
}

/** Counts get separators; integers below 10,000 don't, since they are as often ports, event ids, PIDs or years. */
function numberText(value: number): string {
  return Number.isInteger(value) && Math.abs(value) < 10_000 ? String(value) : formatNumber(value)
}

function ScalarText({ value }: { value: Scalar }): ReactNode {
  if (value === null) return <span className="muted">not given</span>
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (typeof value === 'number') return <span className="output-number">{numberText(value)}</span>
  if (TECHNIQUE.test(value)) return <span className="chip">{value}</span>
  if (isTime(value)) return <span title={value}>{formatDate(value)}</span>
  if (value.length > LONG) return <Prose text={value} />
  return looksLikeValue(value) && value.length > 0 ? <code className="output-value">{value}</code> : value
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [state, setState] = useState<'idle' | 'copied' | 'failed'>('idle')
  const show = (next: 'copied' | 'failed') => {
    setState(next)
    window.setTimeout(() => setState('idle'), next === 'copied' ? 1500 : 4000)
  }
  const copy = () => {
    if (!navigator.clipboard) return show('failed')
    navigator.clipboard.writeText(text).then(
      () => show('copied'),
      () => show('failed'),
    )
  }
  return (
    <>
      <button type="button" className="link-button small" onClick={copy} aria-label={`Copy ${label}`}>
        {state === 'copied' ? 'Copied' : 'Copy'}
      </button>
      {state === 'failed' && (
        <span className="field-error" role="alert">
          Couldn't copy: the browser refused. Use JSON and select the text instead.
        </span>
      )}
    </>
  )
}

const cellText = (value: unknown) => (value === null || value === undefined ? '' : typeof value === 'string' ? value : JSON.stringify(value))

function Table({ rows, label }: { rows: Record<string, unknown>[]; label: string }) {
  const [all, setAll] = useState(false)
  const columns = [...new Set(rows.flatMap((row) => Object.keys(row)))]
  const shown = all ? rows : rows.slice(0, ROWS)
  return (
    <>
      <div className="table-wrap output-table">
        <table aria-label={label}>
          <thead>
            <tr>
              {columns.map((column) => (
                <th key={column} scope="col">
                  {humanize(column)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((row, index) => (
              <tr key={index}>
                {columns.map((column) => (
                  <td key={column}>{isScalar(row[column]) ? <ScalarText value={row[column] as Scalar} /> : <InlineJson value={row[column]} />}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length > ROWS && !all && (
        <button type="button" className="link-button small" onClick={() => setAll(true)}>
          Show all {formatNumber(rows.length)}
        </button>
      )}
    </>
  )
}

function InlineJson({ value }: { value: unknown }) {
  if (value === undefined) return null
  return <code className="output-value">{JSON.stringify(value)}</code>
}

/** A list: chips when every item is a short string, bullets otherwise, a table for flat objects. */
function List({ items, label, depth }: { items: unknown[]; label: string; depth: number }) {
  if (items.length === 0) return <p className="muted">None</p>
  if (items.every((item) => typeof item === 'string' && item.length <= CHIP)) {
    return (
      <ul className="chips" aria-label={label}>
        {(items as string[]).map((item, index) => (
          <li key={index} className="chip">
            {item}
          </li>
        ))}
      </ul>
    )
  }
  if (items.every(isScalar)) {
    return (
      <ul className="output-list" aria-label={label}>
        {(items as Scalar[]).map((item, index) => (
          <li key={index}>
            <ScalarText value={item} />
          </li>
        ))}
      </ul>
    )
  }
  if (items.every(isFlat)) return <Table rows={items as Record<string, unknown>[]} label={label} />
  return (
    <ol className="output-items" aria-label={label}>
      {items.map((item, index) => (
        <li key={index}>
          <Value value={item} label={`${label} ${index + 1}`} depth={depth + 1} />
        </li>
      ))}
    </ol>
  )
}

/** What Copy puts on the clipboard: one value per line for lists, tab-separated rows (with a header) for tables. */
function copyText(items: unknown[]): string {
  if (items.every(isFlat)) {
    const rows = items as Record<string, unknown>[]
    const columns = [...new Set(rows.flatMap((row) => Object.keys(row)))]
    return [columns.join('\t'), ...rows.map((row) => columns.map((column) => cellText(row[column])).join('\t'))].join('\n')
  }
  return items.map(cellText).join('\n')
}

function Facts({ entries }: { entries: [string, Scalar][] }) {
  return (
    <dl className="draft-approval-facts output-facts">
      {entries.map(([key, value]) => (
        <Fragment key={key}>
          <dt>{humanize(key)}</dt>
          <dd>
            <ScalarText value={value} />
          </dd>
        </Fragment>
      ))}
    </dl>
  )
}

function Value({ value, label, depth }: { value: unknown; label: string; depth: number }): ReactNode {
  if (depth > DEPTH) return <InlineJson value={value} />
  if (isScalar(value)) return typeof value === 'string' && !isShort(value) ? <Prose text={value} block /> : <ScalarText value={value} />
  if (Array.isArray(value)) return <List items={value} label={label} depth={depth} />
  if (isRecord(value)) return <Sections object={value} depth={depth} />
  return <InlineJson value={value} />
}

/** An object's keys in order: consecutive short values gather into one facts list, everything else is a section. */
function Sections({ object, depth }: { object: Record<string, unknown>; depth: number }) {
  const blocks: ReactNode[] = []
  let facts: [string, Scalar][] = []
  const flush = () => {
    if (facts.length > 0) blocks.push(<Facts key={`facts-${blocks.length}`} entries={facts} />)
    facts = []
  }
  for (const [key, value] of Object.entries(object)) {
    if (isShort(value)) {
      facts.push([key, value as Scalar])
      continue
    }
    flush()
    const heading = humanize(key) + (Array.isArray(value) ? ` (${formatNumber(value.length)})` : '')
    const Heading = depth === 0 ? 'h3' : 'h4'
    blocks.push(
      <section key={key} className="output-section" aria-label={humanize(key)}>
        <div className="output-heading">
          <Heading>{heading}</Heading>
          {Array.isArray(value) && value.length > 0 && <CopyButton text={copyText(value)} label={humanize(key)} />}
        </div>
        <Value value={value} label={humanize(key)} depth={depth + 1} />
      </section>,
    )
  }
  flush()
  return <>{blocks}</>
}

/** The output, formatted: an object by its keys, anything else as one value. */
export function OutputView({ value }: { value: unknown }) {
  if (value === null || value === undefined) return <p className="muted">No output.</p>
  return (
    <div className="output-view">
      {isRecord(value) ? <Sections object={value} depth={0} /> : <Value value={value} label="Output" depth={0} />}
    </div>
  )
}

/** Formatted or JSON: how a result or a decision's evidence is shown. */
export function ShowAs({ json, onChange, label }: { json: boolean; onChange: (json: boolean) => void; label: string }) {
  return (
    <div className="segmented" role="group" aria-label={label}>
      {([false, true] as const).map((candidate) => (
        <button
          key={String(candidate)}
          type="button"
          aria-pressed={candidate === json}
          className={candidate === json ? 'is-selected' : undefined}
          onClick={() => onChange(candidate)}
        >
          {candidate ? 'JSON' : 'Formatted'}
        </button>
      ))}
    </div>
  )
}
