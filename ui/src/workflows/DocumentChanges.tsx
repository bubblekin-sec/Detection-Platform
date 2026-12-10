import { useMemo } from 'react'

import { formatNumber } from '../format'
import { diffDocuments, type DiffLine, type DocumentDiff } from './diff'

type Doc = Record<string, unknown>

const MARK = { added: '+', removed: '−', same: ' ', skipped: '⋯' } as const

/** What differs between two versions of a library document, as lines added and removed. */
export function DocumentChanges({ before, after }: { before: Doc; after: Doc }) {
  return <Sections diff={useDiff(before, after)!} />
}

/**
 * In an editor: what saving changes from the version the edit started from. Open for an assistant draft, where this
 * is what a person approves; folded to its counts for their own edit. `after` is null while the text doesn't parse.
 */
export function EditChanges({ before, after, version, open }: { before: Doc; after: Doc | null; version: number; open: boolean }) {
  const diff = useDiff(before, after)
  return (
    <details className="panel document-changes" open={open}>
      <summary>
        Changes from version {version}: {diff ? countText(diff) : "can't be shown until the text parses"}
      </summary>
      {diff && <Sections diff={diff} />}
    </details>
  )
}

/** Compared again only when either document says something else, however often it is parsed afresh. */
function useDiff(before: Doc, after: Doc | null): DocumentDiff | null {
  const beforeText = JSON.stringify(before)
  const afterText = after && JSON.stringify(after)
  return useMemo(
    () => (afterText === null ? null : diffDocuments(JSON.parse(beforeText) as Doc, JSON.parse(afterText) as Doc)),
    [beforeText, afterText],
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
          {/* Focusable, so a long comparison scrolls from the keyboard. */}
          <div className="diff" tabIndex={0} role="group" aria-label={section.name ?? 'Definition'}>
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
      <Text>{line.text ? <Visible text={line.text} /> : ' '}</Text>
    </div>
  )
}

const HIDDEN = /([\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}\p{Default_Ignorable_Code_Point}])/u

/**
 * Text with each character a reader couldn't see, or that reorders the ones around it, written out as U+202E: a model
 * may have written it, and what the next model reads must be what the person approving it read.
 */
function Visible({ text }: { text: string }) {
  return text.split(HIDDEN).map((part, index) =>
    index % 2 === 0 || part === '\t' ? (
      part
    ) : (
      <mark key={index} className="diff-hidden" title="A character that doesn't show">
        U+{part.codePointAt(0)!.toString(16).toUpperCase().padStart(4, '0')}
      </mark>
    ),
  )
}
