import { useMemo } from 'react'

import { formatNumber } from '../format'
import { diffDocuments, type DiffLine, type DocumentDiff } from './diff'

type Doc = Record<string, unknown>

const MARK = { added: '+', removed: '−', same: ' ', skipped: '⋯' } as const

/** What differs between two versions of a library document, as lines added and removed. */
export function DocumentChanges({ before, after }: { before: Doc; after: Doc }) {
  const diff = useMemo(() => diffDocuments(before, after), [before, after])
  return <Sections diff={diff} />
}

/**
 * In an editor: what saving changes from the version the edit started from. Open for an assistant draft, where this
 * is what a person approves; folded to its counts for their own edit. `after` is null while the text doesn't parse.
 */
export function EditChanges({ before, after, version, open }: { before: Doc; after: Doc | null; version: number; open: boolean }) {
  const key = after && JSON.stringify(after)
  const beforeKey = JSON.stringify(before)
  const diff = useMemo(
    () => (key === null ? null : diffDocuments(JSON.parse(beforeKey) as Doc, JSON.parse(key) as Doc)),
    [beforeKey, key],
  )
  return (
    <details className="panel document-changes" open={open}>
      <summary>
        Changes from version {version}: {diff ? countText(diff) : "can't be shown until the text parses"}
      </summary>
      {diff && <Sections diff={diff} />}
    </details>
  )
}

function countText({ added, removed }: DocumentDiff): string {
  if (added + removed === 0) return 'none'
  return `${formatNumber(added)} line${added === 1 ? '' : 's'} added, ${formatNumber(removed)} removed`
}

function Sections({ diff }: { diff: DocumentDiff }) {
  if (diff.sections.length === 0) return <p className="muted">The two are the same.</p>
  return (
    <>
      {diff.sections.map((section) => (
        <section key={section.name ?? ''} className="diff-section" aria-label={`Changes to ${section.name ?? 'the definition'}`}>
          {section.name !== null && <h4>{section.name}</h4>}
          <div className={section.name === null ? 'diff' : 'diff diff-prose'}>
            {section.lines.map((line, index) => (
              <Line key={index} line={line} />
            ))}
          </div>
        </section>
      ))}
    </>
  )
}

function Line({ line }: { line: DiffLine }) {
  const Text = line.kind === 'added' ? 'ins' : line.kind === 'removed' ? 'del' : 'span'
  return (
    <div className={`diff-line is-${line.kind}`}>
      <span className="diff-mark">{MARK[line.kind]}</span>
      <Text>{line.text || ' '}</Text>
    </div>
  )
}
