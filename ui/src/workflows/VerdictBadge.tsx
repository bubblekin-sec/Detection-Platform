import type { CoverageVerdict } from '../api'
import { VERDICT_TEXT } from './coverage'

const VERDICT_GLYPH: Record<CoverageVerdict, string> = {
  covered: '●',
  partially_covered: '◐',
  not_covered: '○',
  not_assessed: '',
}

/** A coverage verdict as words, with a glyph and colour as a second cue (never the only one). */
export function VerdictBadge({ verdict }: { verdict: CoverageVerdict }) {
  return (
    <span className={`verdict-badge verdict-${verdict}`}>
      {VERDICT_GLYPH[verdict] && <span aria-hidden="true">{VERDICT_GLYPH[verdict]} </span>}
      {VERDICT_TEXT[verdict]}
    </span>
  )
}
