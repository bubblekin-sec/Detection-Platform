import type { ReviewStatus, RunStatusFilter } from '../api'

/** The Runs page's filters, as its URL holds them: `?workflow=&status=&decision=&article=`. */
export interface RunsQuery {
  workflow: string | null
  status: RunStatusFilter | null
  decision: ReviewStatus | null
  article: number | null
}

export function parseRunsQuery(search: string): RunsQuery {
  const query = new URLSearchParams(search)
  const status = query.get('status')
  const decision = query.get('decision')
  const article = Number(query.get('article'))
  return {
    workflow: query.get('workflow') || null,
    status: status === 'active' || status === 'attention' || status === 'finished' ? status : null,
    decision: decision === 'waiting' || decision === 'approved' || decision === 'rejected' ? decision : null,
    article: Number.isInteger(article) && article > 0 ? article : null,
  }
}

export function runsHref(query: RunsQuery): string {
  const params = new URLSearchParams()
  if (query.workflow) params.set('workflow', query.workflow)
  if (query.status) params.set('status', query.status)
  if (query.decision) params.set('decision', query.decision)
  if (query.article) params.set('article', String(query.article))
  const text = params.toString()
  return text ? `/workflow-runs?${text}` : '/workflow-runs'
}
