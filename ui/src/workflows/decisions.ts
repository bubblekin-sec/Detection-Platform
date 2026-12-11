import type { DecisionSummary, ReviewRequest } from '../api'
import { formatDate } from '../format'

/** A run's decisions in words, lower case, for after its status: "decision waiting", "approved by local". */
export function decisionWords(decision: DecisionSummary | null | undefined): string | null {
  if (!decision) return null
  if (decision.waiting > 1) return `${decision.waiting} decisions waiting`
  if (decision.waiting === 1) return 'decision waiting'
  return `${decision.status} by ${decision.decided_by ?? 'someone'}`
}

/** The same, as a sentence's start: "Decision waiting", "Approved by local". */
export function decisionLabel(decision: DecisionSummary | null | undefined): string | null {
  const words = decisionWords(decision)
  return words && words[0].toUpperCase() + words.slice(1)
}

/** One request's state: "Approved by local · 11 Dec 2026, 14:05 UTC". */
export function decidedLine(request: ReviewRequest): string {
  const how = request.status === 'approved' ? 'Approved' : 'Rejected'
  return `${how} by ${request.decided_by ?? 'someone'}${request.decided_at ? ` · ${formatDate(request.decided_at)}` : ''}`
}
