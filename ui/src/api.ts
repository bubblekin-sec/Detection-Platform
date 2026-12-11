export type SourceOrigin = 'huntable_seed' | 'user'

export interface Source {
  id: number
  slug: string
  name: string
  url: string
  rss_url: string | null
  active: boolean
  check_frequency_seconds: number
  description: string | null
  origin: SourceOrigin
  config: Record<string, unknown>
  last_checked_at: string | null
  last_error: string | null
}

export interface SourceCreate {
  name: string
  url: string
  rss_url: string
}

export type SourceUpdate = Partial<{
  name: string
  url: string
  rss_url: string | null
  active: boolean
}>

export interface FetchSummary {
  new: number
  duplicates: number
  too_short: number
  filtered: number
}

export interface ArticleSummary {
  id: number
  url: string
  title: string
  author: string | null
  published_at: string | null
  fetched_at: string
  word_count: number
  excerpt: string
  source: { id: number; slug: string; name: string }
  priority?: PriorityBrief | null // null when not scored for the profile's latest version
  pipeline?: PipelineBrief | null // the list always sends one; detail sends null before any profile exists
}

export type Band = 'Excellent' | 'Good' | 'Fair' | 'Poor' | 'Very Poor'

export interface PriorityBrief {
  score: number
  band: Band
  terms: Record<string, string[]> // keyword chips: the strong buckets (perfect, lolbas, intelligence)
}

export interface PipelineBrief {
  status: PipelineState
  run_id: number | null
  rules: number
}

export interface PriorityDetail extends PriorityBrief {
  threshold: number | null
  profile_version: number
  stale: boolean
  buckets: Record<string, { terms: string[]; count: number; points: number; max_points: number }>
  spans: { start: number; end: number; bucket: string; term: string }[] // UTF-16 offsets into content_text
  spans_truncated: boolean
}

export interface ArticleDetail extends Omit<ArticleSummary, 'priority'> {
  content_text: string
  priority?: PriorityDetail | null
}

export type RunStatus = 'queued' | 'running' | 'filtered_out' | 'succeeded' | 'failed'

export interface StageResult {
  stage: string
  status: 'passed' | 'filtered' | 'failed'
  output: Record<string, unknown>
  compiled_prompt: string | null
  model: string | null
  input_tokens: number | null
  output_tokens: number | null
  cache_read_tokens: number | null
  started_at: string
  finished_at: string
}

export interface Observable {
  id: number
  field_name: string
  value: string
  evidence: string
  evidence_verified: boolean
  tags: Record<string, string>
  evidence_span?: { start: number; end: number } | null // UTF-16 offsets into the article text; verified only
}

export interface RuleQuery {
  id: number
  target: string
  origin: 'converted' | 'llm' | 'human_edit'
  query_text: string | null
  status: 'ok' | 'failed'
  error: string | null
  warnings: string[]
  stale: boolean
  /** Tables the query reads that the organisation doesn't collect (TELEMETRY_TABLES). */
  missing_tables?: string[]
}

export interface DetectionRule {
  id: string
  title: string
  level: string | null
  status: 'pending_review' | 'approved' | 'rejected'
  group: { platform: string; telemetry_category: string }
  observable_ids: number[]
  sigma_yaml: string
  sigma_hash: string
  rationale: string | null
  queries: RuleQuery[]
  /** An earlier rule with the same log source and near-identical values (Jaccard `similarity`). */
  duplicate_of?: { id: string; title: string; status: DetectionRule['status']; article_id: number; similarity: number } | null
}

/** The coverage gap a rule was drafted for (rules drafted by an `article-coverage` run). */
export interface DraftBehaviour {
  index: number
  summary: string
  quote: string
  techniques: string[]
  platform: string | null
  verdict: 'partially_covered' | 'not_covered'
  reason: string | null
}

/** A rule comes from exactly one run: a detection pipeline run (`run_id`) or a coverage run (`workflow_run_id`). */
export interface RuleDetail extends DetectionRule {
  run_id: number | null
  workflow_run_id: number | null
  behaviour: DraftBehaviour | null // with workflow_run_id
  reviewer_note: string | null
  reviewed_at: string | null
  created_at: string
  article: { id: number; title: string; url: string }
}

export type RuleUpdate = Partial<{
  status: DetectionRule['status']
  reviewer_note: string | null
  sigma_yaml: string
  kql: string
  expected_sigma_hash: string
}>

export interface PipelineRun {
  id: number
  article_id: number
  profile: { slug: string; version: number }
  status: RunStatus
  current_step: string | null
  error: string | null
  created_at: string
  started_at: string | null
  finished_at: string | null
  stages: StageResult[]
  observables: Observable[]
  rules: DetectionRule[]
}

/** The API returns every 4xx as {"detail": {"errors": ["field: message" | "message"]}}. */
export class ApiError extends Error {
  readonly status: number
  readonly errors: string[]

  constructor(status: number, errors: string[]) {
    super(errors[0] ?? `Request failed (${status})`)
    this.status = status
    this.errors = errors
  }

  /** Splits "field: message" errors by field name. Errors with no known field go under "". */
  byField(fields: readonly string[]): Record<string, string> {
    const result: Record<string, string> = {}
    for (const error of this.errors) {
      const match = /^([a-z_][a-z0-9_.]*): (.*)$/s.exec(error)
      const key = match && fields.includes(match[1]) ? match[1] : ''
      result[key] ??= match && key ? match[2] : error
    }
    return result
  }

  /** The first error with any "field: " prefix removed, for one-line messages. */
  get summary(): string {
    return this.message.replace(/^[a-z_]+: /, '')
  }
}

/** One-line reason for any failed request, including network failures that never reached the API. */
export function describeError(error: unknown): string {
  return error instanceof ApiError ? error.summary : 'could not reach the server. Check your connection and try again.'
}

/** A request's payload and status (some responses differ only by status, e.g. 201 new version vs 200 unchanged). */
async function send<T>(method: string, path: string, body?: unknown): Promise<{ status: number; payload: T }> {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const payload: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const errors = (payload as { detail?: { errors?: unknown } } | null)?.detail?.errors
    throw new ApiError(response.status, Array.isArray(errors) ? errors.map(String) : [])
  }
  return { status: response.status, payload: payload as T }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  return (await send<T>(method, path, body)).payload
}

export const listSources = () => request<Source[]>('GET', '/api/sources')
export const createSource = (body: SourceCreate) => request<Source>('POST', '/api/sources', body)
export const updateSource = (id: number, body: SourceUpdate) => request<Source>('PATCH', `/api/sources/${id}`, body)
export const fetchSourceNow = (id: number) => request<FetchSummary>('POST', `/api/sources/${id}/fetch`)
/** `query`: a query string from articleQuery.toApiQuery ('' for the default list). */
export const listArticles = (query = '') => request<ArticleSummary[]>('GET', `/api/articles${query}`)
export const getArticle = (id: number) => request<ArticleDetail>('GET', `/api/articles/${id}`)
export const listArticleRuns = (articleId: number) => request<PipelineRun[]>('GET', `/api/articles/${articleId}/runs`)
export const queueRun = (articleId: number, profile = 'detection') =>
  request<PipelineRun>('POST', `/api/articles/${articleId}/runs`, { profile })
export const getRun = (id: number) => request<PipelineRun>('GET', `/api/runs/${id}`)
export const cancelRun = (id: number) => request<PipelineRun>('POST', `/api/runs/${id}/cancel`)

/** Whether a worker is processing the queue (a heartbeat in the last 30 s). */
export interface WorkerStatus {
  alive: boolean
  last_seen_at: string | null
  queued: number
  running: number
  orphaned: number // running runs whose worker stopped
}
export const getWorkerStatus = () => request<WorkerStatus>('GET', '/api/worker')
/** Same-origin download of every approved rule as one multi-document Sigma YAML file. */
export const RULES_EXPORT_URL = '/api/rules/export'
/** Rules newest first, in one status and/or from one article (every run of it). */
export function listRules(filter: { status?: DetectionRule['status']; articleId?: number }) {
  const params = new URLSearchParams()
  if (filter.status) params.set('status', filter.status)
  if (filter.articleId !== undefined) params.set('article_id', String(filter.articleId))
  return request<RuleDetail[]>('GET', `/api/rules?${params}`)
}
/** An article in the review queue (`GET /api/rules/by-article`), with what helps pick the next one. */
export interface ReviewArticle {
  article: { id: number; title: string; url: string; source: { id: number; name: string } }
  priority: { score: number; band: Band } | null
  relevance: { score: number; min_score: number } | null
  run_id: number | null // the pipeline run with its newest rules; null when every rule was drafted by a coverage run
  workflow_run_id: number | null // the newest coverage run that drafted rules for it
  rules: Record<DetectionRule['status'], number>
  duplicates: number
  last_decided_at: string | null
}
export const listReviewArticles = (status: DetectionRule['status']) =>
  request<ReviewArticle[]>('GET', `/api/rules/by-article?status=${status}`)
export const getRuleCounts = () => request<Record<DetectionRule['status'], number>>('GET', '/api/rules/counts')
export const getDashboard = () => request<Dashboard>('GET', '/api/dashboard')

export type PipelineState = 'not_run' | 'in_progress' | 'filtered' | 'failed' | 'no_rules' | 'rules'

export interface Dashboard {
  profile: { slug: string; version: number } | null // null before any profile is seeded
  funnel: {
    fetched: number
    above_threshold: number
    run: number
    relevant: number
    with_rules: number
    approved: number
    threshold: number | null
  }
  volume: { date: string; articles: number }[]
  bands: Record<string, number>
  top: { id: number; title: string; source: string; score: number; band: string; pipeline: PipelineState }[]
  failing_sources: { id: number; name: string; last_error: string; last_checked_at: string | null }[]
  spend: {
    total: number
    by_model: { model: string; input_tokens: number; output_tokens: number; cache_read_tokens: number; cost: number | null }[]
    by_stage: Record<string, number>
    unpriced_models: string[]
  }
}
export const updateRule = (id: string, body: RuleUpdate) => request<RuleDetail>('PATCH', `/api/rules/${id}`, body)

// Workflow runs (api/app/workflows/router.py). The engine's statuses; `partially_succeeded` means some for_each items
// failed and the rest succeeded.
export type WorkflowRunStatus = 'queued' | 'running' | 'succeeded' | 'partially_succeeded' | 'failed' | 'cancelled'
export type WorkflowStepStatus = 'running' | 'succeeded' | 'partially_succeeded' | 'failed' | 'skipped'

export interface WorkflowStep {
  step_id: string
  item_key: string // '' outside a for_each, else the item's index
  status: WorkflowStepStatus
  output: unknown
  error: string | null
  tokens_used: number
  model: string | null
  reused_from: number | null // copied from this earlier run by a re-run
  started_at: string
  finished_at: string | null
  trace: AgentTrace | null // an agent step's turns and tool calls (api/workflow_engine/agent.py)
}

/** What a step was given, worked out again from what the run stored (`GET .../steps/{step_id}/input`). It can hold
 * fetched text, like an output: render as text. */
export interface WorkflowStepInput {
  step_id: string
  item_key: string
  type: string
  input: Record<string, unknown> | null // as wired; a for_each's is {items}; null when its `when` skipped it, or with `error`
  in_loop: boolean
  item: unknown // the for_each item, when `in_loop`
  when: { reference: string; compared: unknown; held: boolean } | null
  error: string | null // a reference that could not be resolved
}

export type AgentStop = 'answered' | 'turn_limit' | 'token_limit' | 'budget' | 'cancelled' | 'failed'
export type AgentCallStatus = 'ok' | 'error' | 'invalid_input' | 'refused' | 'too_large'

export interface AgentCall {
  turn: number
  tool: string
  input: Record<string, unknown> | null
  status: AgentCallStatus
  output?: unknown
  error?: string
}

export interface AgentTrace {
  turns: number
  stop: AgentStop
  calls: AgentCall[]
}

export interface WorkflowRunSummary {
  id: number
  workflow: string
  workflow_version: number
  status: WorkflowRunStatus
  input: Record<string, unknown>
  queued_at: string
  started_at: string | null
  finished_at: string | null
  current_step: string | null
  tokens_used: number
  token_budget: number
  error: string | null
  rerun_of: number | null
  trigger?: RunTrigger | null // what queued it, when no person did
  workflow_name?: string // the run's version's name
  article_title?: string | null // when the input names an article that exists (fetched text: render as text)
  decision?: DecisionSummary | null // the review requests its steps asked for
}

export type ReviewStatus = 'waiting' | 'approved' | 'rejected'

/** A run's review requests in brief: `waiting` while any waits, else the latest decision's status. */
export interface DecisionSummary {
  status: ReviewStatus
  count: number
  waiting: number
  decided_by: string | null
  decided_at: string | null
}

/** A decision a workflow's `request_review` step asked a person for (api/app/workflows/reviews.py). */
export interface ReviewRequest {
  id: number
  run_id: number // the run that filed it; a re-run that found it lists it too
  step_id: string
  subject: string
  title: string // these four may hold model-written or tenant text: render as text
  question: string
  evidence: unknown
  status: ReviewStatus
  note: string | null
  decided_by: string | null
  decided_at: string | null
  created_at: string
}

export const listRunReviewRequests = (runId: number) => request<ReviewRequest[]>('GET', `/api/review-requests?run_id=${runId}`)
export const getReviewRequest = (id: number) => request<ReviewRequest>('GET', `/api/review-requests/${id}`)
export const getReviewRequestCounts = () => request<{ waiting: number }>('GET', '/api/review-requests/counts')
/** Approve or reject, once. 409: decided already, and nothing was changed. */
export const decideReviewRequest = (id: number, decision: 'approved' | 'rejected', note: string) =>
  request<ReviewRequest>('POST', `/api/review-requests/${id}/decision`, { decision, note: note.trim() || null })

/** The trigger fire that queued a run: key "article:<id>" or "schedule:<YYYY-MM-DD>[T<HH:MM>]". */
export interface RunTrigger {
  type: string
  key: string
  fired_at: string
}

/** One firing of a workflow's trigger. Only a `queued` one has a run; the others say why in `detail`. */
export interface TriggerFire extends RunTrigger {
  status: 'queued' | 'deferred' | 'skipped'
  run_id: number | null
  detail: string | null
  article_title: string | null // fetched text: render as text
}

export interface WorkflowRun extends WorkflowRunSummary {
  skill_versions: Record<string, number>
  started_by: string
  cancel_requested: boolean
  steps: WorkflowStep[]
}

export type CoverageVerdict = 'covered' | 'partially_covered' | 'not_covered' | 'not_assessed'

/** The `coverage_report` tool's output (api/workflow_engine/coverage.py). */
export interface CoverageReport {
  behaviours: {
    index: number
    summary: string
    quote: string
    techniques: string[]
    platform: string | null
    verdict: CoverageVerdict
    reason: string | null
    rules: {
      id: string
      title: string
      query_language: string
      techniques: string[]
      coverage: 'full' | 'partial'
      reason: string
    }[]
    candidates: number
    dropped_rules: string[]
    adjusted: string | null
  }[]
  techniques: { id: string; verdict: CoverageVerdict; behaviours: number[]; unassessed: number; rules: string[] }[]
  counts: Record<CoverageVerdict, number>
}

export const COVERAGE_WORKFLOW = 'article-coverage'
export const listWorkflowRuns = (workflow: string, articleId?: number) =>
  request<WorkflowRunSummary[]>(
    'GET',
    `/api/workflow-runs?workflow=${encodeURIComponent(workflow)}${articleId === undefined ? '' : `&article_id=${articleId}`}`,
  )
/** A workflow's latest trigger fires, newest first; `held` keeps only those that started no run. */
export const listTriggerFires = (workflow: string, options: { held?: boolean; limit?: number } = {}) =>
  request<TriggerFire[]>(
    'GET',
    `/api/workflows/${encodeURIComponent(workflow)}/trigger-fires?limit=${options.limit ?? 20}${options.held ? '&started=false' : ''}`,
  )
/** The Runs page's filters: a workflow (none: every one but the library assistant), a status or group of them, an article. */
export type RunStatusFilter = 'active' | 'attention' | 'finished'
export interface RunFilters {
  workflow?: string
  status?: RunStatusFilter
  decision?: ReviewStatus
  articleId?: number
  limit?: number
}
export const searchWorkflowRuns = (filters: RunFilters) => {
  const query = new URLSearchParams()
  if (filters.workflow) query.set('workflow', filters.workflow)
  if (filters.status) query.set('status', filters.status)
  if (filters.decision) query.set('decision', filters.decision)
  if (filters.articleId !== undefined) query.set('article_id', String(filters.articleId))
  query.set('limit', String(filters.limit ?? 50))
  return request<WorkflowRunSummary[]>('GET', `/api/workflow-runs?${query}`)
}
export const getWorkflowRun = (id: number) => request<WorkflowRun>('GET', `/api/workflow-runs/${id}`)
/** One step's input and what its `when` compared; `itemKey` names the item for a step inside a for_each. */
export const getWorkflowStepInput = (runId: number, stepId: string, itemKey = '') =>
  request<WorkflowStepInput>(
    'GET',
    `/api/workflow-runs/${runId}/steps/${encodeURIComponent(stepId)}/input${itemKey === '' ? '' : `?item_key=${encodeURIComponent(itemKey)}`}`,
  )
/** Queue a run of the latest version, or of `version`. 422: input errors ("input.<name>: ..."); 409: the version no
 * longer fits the current skills or tools (a summary, then field-path errors). */
export const startWorkflowRun = (workflow: string, input: Record<string, unknown>, version?: number) =>
  request<WorkflowRun>('POST', `/api/workflows/${encodeURIComponent(workflow)}/runs`, version === undefined ? { input } : { input, version })

// ---------- The library: skill and workflow definitions (immutable versions) ----------

export type DefinitionKind = 'workflow' | 'skill'

/** One library entry, from its latest version. Workflow fields are null on skills and the reverse. */
export interface DefinitionSummary {
  slug: string
  name: string
  description: string
  latest_version: number
  updated_at: string
  author: string
  inputs: { name: string; type: string }[] | null
  steps: number | null // top-level steps
  loops: number | null // for_each steps among them
  model_tier: 'fast' | 'strong' | null
  used_by: string[] | null // workflows whose latest version calls the skill
  allowed_tools: string[] | null // an agent skill's tools; null for a workflow or a skill that calls none
  max_turns: number | null
  max_step_tokens: number | null
  archived_at?: string | null // out of use until restored
  archived_by?: string | null
}

export interface VersionSummary {
  version: number
  author: string
  created_at: string
}

export interface DefinitionVersion {
  slug: string
  name: string
  version: number
  author: string
  created_at: string
  document: Record<string, unknown>
  archived_at?: string | null // the whole definition, whichever version this is
  archived_by?: string | null
}

const definitionsPath = (kind: DefinitionKind) => (kind === 'workflow' ? '/api/workflows' : '/api/skills')

/** The definitions in use, or with `archived` the archived ones instead. */
export const listDefinitions = (kind: DefinitionKind, options: { archived?: boolean } = {}) =>
  request<DefinitionSummary[]>('GET', `${definitionsPath(kind)}${options.archived ? '?archived=true' : ''}`)
/** Take a definition out of use (409: a workflow in use calls the skill), or put it back. Nothing is deleted. */
export const archiveDefinition = (kind: DefinitionKind, slug: string) =>
  request<DefinitionVersion>('POST', `${definitionsPath(kind)}/${encodeURIComponent(slug)}/archive`)
export const restoreDefinition = (kind: DefinitionKind, slug: string) =>
  request<DefinitionVersion>('POST', `${definitionsPath(kind)}/${encodeURIComponent(slug)}/restore`)

/** A tool a workflow step can name (Python code in the repository), with its JSON Schemas. */
export interface ToolInfo {
  name: string
  description: string
  for_agents: boolean // an agent skill may list it in allowed_tools
  input_schema: { properties?: Record<string, { type?: string; description?: string }>; required?: string[] }
  output_schema: Record<string, unknown>
  data_query_version: number | null // a saved data query's latest version; null for a tool built into the platform
  kind?: ToolKind // where it comes from (optional in fixtures; the API always sends it)
  access?: ToolAccess | null // what it touches (api/app/workflows/tool_kinds.py)
  assistant?: boolean // one of the library assistant's own tools
}
export type ToolKind = 'code' | 'data_query' | 'hunting_query'
export type ToolAccess = 'computes' | 'reads_platform' | 'reads_tenant' | 'outside_service' | 'writes_draft' | 'asks_person'
/** One tool with the workflows and agent skills whose latest versions use it. */
export interface ToolDetail extends ToolInfo {
  workflows: string[]
  skills: string[]
}
export const listTools = () => request<ToolInfo[]>('GET', '/api/tools')
export const getTool = (name: string) => request<ToolDetail>('GET', `/api/tools/${encodeURIComponent(name)}`)
export const listDefinitionVersions = (kind: DefinitionKind, slug: string) =>
  request<VersionSummary[]>('GET', `${definitionsPath(kind)}/${encodeURIComponent(slug)}/versions`)
/** The latest version, or `version`. */
export const getDefinition = (kind: DefinitionKind, slug: string, version?: number) =>
  request<DefinitionVersion>(
    'GET',
    `${definitionsPath(kind)}/${encodeURIComponent(slug)}${version === undefined ? '' : `/versions/${version}`}`,
  )
/** Save as the next version. `created` is false when the document is identical to the latest version (nothing saved).
 * 422 lists "field.path: message" errors; nothing is saved. */
export async function saveDefinition(kind: DefinitionKind, slug: string, document: Record<string, unknown>) {
  const { status, payload } = await send<DefinitionVersion>('PUT', `${definitionsPath(kind)}/${encodeURIComponent(slug)}`, document)
  return { saved: payload, created: status === 201 }
}
/** Validate a workflow exactly as saving it would, without saving: resolves when valid, 422 with the problems otherwise. */
export const checkWorkflow = (slug: string, document: Record<string, unknown>) =>
  request<{ errors: string[] }>('POST', `/api/workflows/${encodeURIComponent(slug)}/validate`, document)

// Saved data queries (assistant authoring 6.3–6.5): read-only queries over allowlisted datasets, each a tool once saved.

export interface DataQuerySummary {
  name: string
  hidden_by_built_in_tool: boolean // a built-in tool took the name after it was saved: callers get that tool
  description: string
  dataset: string
  latest_version: number
  author: string
  updated_at: string
}

export interface DataQueryVersion {
  name: string
  hidden_by_built_in_tool: boolean
  version: number
  author: string
  created_at: string
  document: Record<string, unknown>
}

/** What a query reads, returns and may do, written by the platform from the checked document. */
export interface DataQueryExplanation {
  dataset: { name: string; description: string }
  reads: { field: string; type: string; description: string; untrusted: boolean; profile: boolean; returned: boolean }[]
  profile: { slug: string; version: number; priority_threshold: number | null } | null
  filters: string[]
  input_schema: Record<string, unknown>
  shape: string
  columns: { name: string; type: string; nullable: boolean; source: string }[]
  order: string | null
  limit: number | null
  rows: string // how many rows it returns, and when the result says `truncated`
  no_filters: string | null // what having no filters means for this query; null when it has filters
  row_cap: number
  timeout_seconds: number
  role: string
  latest_version: number | null // null for a new query
  used_by: { workflows: string[]; skills: string[] }
}

const dataQueryPath = (name: string) => `/api/data-queries/${encodeURIComponent(name)}`
export const listDataQueries = () => request<DataQuerySummary[]>('GET', '/api/data-queries')
/** The latest version, or `version`. */
export const getDataQuery = (name: string, version?: number) =>
  request<DataQueryVersion>('GET', `${dataQueryPath(name)}${version === undefined ? '' : `/versions/${version}`}`)
export const listDataQueryVersions = (name: string) => request<VersionSummary[]>('GET', `${dataQueryPath(name)}/versions`)
/** Check exactly as saving would, without saving: the explanation when valid, 422 with the problems otherwise. */
export const checkDataQuery = (name: string, document: Record<string, unknown>) =>
  request<{ errors: string[]; explanation: DataQueryExplanation }>('POST', `${dataQueryPath(name)}/validate`, document)
/** Save as the next version; `created` is false when identical to the latest (nothing saved). */
export async function saveDataQuery(name: string, document: Record<string, unknown>) {
  const { status, payload } = await send<DataQueryVersion>('PUT', dataQueryPath(name), document)
  return { saved: payload, created: status === 201 }
}

// Saved hunting queries (assistant authoring 7.8): KQL or XQL a person approved to run against the live tenant from a
// workflow's fixed step; never offered to agents.

export type HuntingPlatform = 'defender' | 'xsiam'

export interface HuntingQuerySummary {
  name: string
  hidden_by_built_in_tool: boolean
  description: string
  platform: HuntingPlatform
  latest_version: number
  author: string
  updated_at: string
}

export interface HuntingQueryVersion {
  name: string
  hidden_by_built_in_tool: boolean
  version: number
  author: string
  created_at: string
  document: Record<string, unknown>
}

/** What a hunting query sends, reads and may return, written by the platform from the checked document. */
export interface HuntingExplanation {
  platform: HuntingPlatform
  platform_name: string
  sent: string // the exact text sent; with inputs, `let <name> = <<name>>;` lines stand for each value's literal
  inputs: { name: string; type: string; description: string | null; constraints: string; literal: string }[]
  tables: { name: string; collected: boolean | null }[] // collected: in Defender's telemetry inventory; null for XSIAM
  columns: string[]
  warnings: string[] // about this text, as "query: ..."
  lookback_hours: number
  limit: number | null
  row_cap: number
  rows: string
  timeout_seconds: number
  notices: string[] // what running any hunting query means, and whether this one changes its callers' inputs
  inputs_changed: boolean // saving changes what its callers must pass; the last notice says which callers
  agents_can_call: boolean
  latest_version: number | null
  used_by: { workflows: string[]; skills: string[] }
}

const huntingQueryPath = (name: string) => `/api/hunting-queries/${encodeURIComponent(name)}`
export const listHuntingQueries = () => request<HuntingQuerySummary[]>('GET', '/api/hunting-queries')
/** The latest version, or `version`. */
export const getHuntingQuery = (name: string, version?: number) =>
  request<HuntingQueryVersion>('GET', `${huntingQueryPath(name)}${version === undefined ? '' : `/versions/${version}`}`)
export const listHuntingQueryVersions = (name: string) =>
  request<VersionSummary[]>('GET', `${huntingQueryPath(name)}/versions`)
/** Check exactly as saving would, without saving or sending: the explanation when valid, 422 with the problems. */
export const checkHuntingQuery = (name: string, document: Record<string, unknown>) =>
  request<{ errors: string[]; explanation: HuntingExplanation }>('POST', `${huntingQueryPath(name)}/validate`, document)
/** Save as the next version; `created` is false when identical to the latest (nothing saved). */
export async function saveHuntingQuery(name: string, document: Record<string, unknown>) {
  const { status, payload } = await send<HuntingQueryVersion>('PUT', huntingQueryPath(name), document)
  return { saved: payload, created: status === 201 }
}

export const cancelWorkflowRun = (id: number) => request<WorkflowRun>('POST', `/api/workflow-runs/${id}/cancel`)
export const rerunWorkflowRun = (id: number) => request<WorkflowRun>('POST', `/api/workflow-runs/${id}/rerun`)

// ---------- The library assistant (slice 7): replies are worker runs; drafts are never versions ----------

export interface AssistantTurn {
  role: 'user' | 'assistant'
  text: string
}

/** A definition the assistant saved for a person to review; it becomes a version only when saved in the editor. */
/** What the assistant proposed: a definition or data query to save in its editor, or the spec of a tool for a developer
 * to build. */
/** `run_request`: a run of a saved workflow the assistant proposed; document is {kind, workflow, version, input},
 * base_version the version it would run. Only a person starts it (startWorkflowRun). */
export type DraftKind = DefinitionKind | 'tool_request' | 'data_query' | 'hunting_query' | 'run_request'

export interface Draft {
  id: number
  kind: DraftKind
  slug: string
  name: string
  note: string
  author: string
  run_id: number | null
  created_at: string
  document: Record<string, unknown>
  base_version: number | null // the latest saved version when the draft was made; null: new to the library
  latest_version: number | null // the latest saved version now; newer than base_version: saving drops its changes
}

export const ASSISTANT_WORKFLOW = 'assistant'
/** Queue one assistant reply (a worker runs it). 429: today's messages are used up or the assistant is off; 409: the
 * assistant workflow is not seeded. `conversation`: at most 10 earlier messages, oldest first. */
export const sendAssistantMessage = (message: string, conversation: AssistantTurn[], editing?: AssistantEditing) =>
  request<WorkflowRun>('POST', '/api/assistant/messages', { message, conversation, ...(editing && { editing }) })
/** How many of today's (UTC) messages are left. */
export const getAssistantUsage = () => request<{ limit: number; left: number }>('GET', '/api/assistant/usage')
/** The workflow open in the editor, sent with a message: its JSON text as it is now, the selected step, and what the last
 * check reported. */
export interface AssistantEditing {
  document: string
  selected_step?: string
  problems?: string[]
}
export const listRunDrafts = (runId: number) => request<Draft[]>('GET', `/api/drafts?run_id=${runId}`)
export const getDraft = (id: number) => request<Draft>('GET', `/api/drafts/${id}`)
