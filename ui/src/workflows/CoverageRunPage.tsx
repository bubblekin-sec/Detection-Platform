import { Fragment, useEffect, useRef, useState, type MouseEvent, type ReactNode } from 'react'

import {
  ASSISTANT_WORKFLOW,
  COVERAGE_WORKFLOW,
  getDefinition,
  listRules,
  listWorkflowRuns,
  type AgentTrace,
  type CoverageReport,
  type CoverageVerdict,
  type RuleDetail,
  type WorkflowRun,
  type WorkflowStep,
} from '../api'
import { formatNumber as number, plural } from '../format'
import { definitionHref, followLink, reveal } from '../routes'
import { RULE_STATUS_LABELS } from '../labels'
import { WorkerBanners } from '../RunSections'
import { AgentCalls } from './AgentCalls'
import {
  articleId as articleIdOf,
  articleTitle,
  candidatesFor,
  judgeTraceFor,
  corrections,
  draftFor,
  draftingProgress,
  duration,
  groupByVerdict,
  judgingProgress,
  reportOf,
  RUN_STATUS_TEXT,
  stepLabel,
  stepModel,
  stepSummary,
  stepTokens,
  stoppedAt,
  VERDICT_TEXT,
  type Behaviour,
  type Candidate,
  type CoverageView,
  type DraftState,
} from './coverage'
import { queuedBy } from './definitions'
import { OutputView } from './OutputView'
import { useWorkflowRun } from './useWorkflowRun'
import { VerdictBadge } from './VerdictBadge'

const STEP_STATUS: Record<WorkflowStep['status'], string> = {
  running: 'Running',
  succeeded: 'Done',
  partially_succeeded: 'Done with errors',
  failed: 'Failed',
  skipped: 'Skipped',
}

const RELATION: Record<string, string> = {
  exact: 'same technique',
  parent_technique: 'parent technique',
  sub_technique: 'sub-technique',
  text: 'matched by description',
}

/** Opens the article, on its Rules view when given (where drafted rules are reviewed). */
type OpenArticle = (articleId: number, view?: 'rules') => void

/**
 * One coverage run (the `article-coverage` workflow): which of an article's behaviours the detection catalog would
 * catch, gaps first, by behaviour or by technique (`?by=technique`), the rule drafted for each gap, with the run's
 * steps and what it corrected.
 */
export function CoverageRunPage({
  id,
  view,
  onViewChange,
  onOpenArticle,
  onOpenRun,
  onNavigate,
  back,
  pollMs,
}: {
  id: number
  view: CoverageView
  onViewChange: (view: CoverageView) => void
  onOpenArticle: OpenArticle
  onOpenRun: (runId: number) => void
  onNavigate?: (href: string) => void // to the workflow version in the library
  back?: { label: string; href: string } // the Runs list it was opened from, with its filters
  pollMs?: number
}) {
  const state = useWorkflowRun(id, pollMs)
  const { run, active } = state
  const articleId = run ? articleIdOf(run) : null

  // Another workflow's steps, from the version the run uses: what each ran, and which one is the result.
  const [steps, setSteps] = useState<DefinedStep[] | null>(null)
  const pinned = run && run.workflow !== COVERAGE_WORKFLOW ? `${run.workflow_version}@${run.workflow}` : null
  useEffect(() => {
    if (!pinned) return
    const at = pinned.indexOf('@')
    let current = true
    getDefinition('workflow', pinned.slice(at + 1), Number(pinned.slice(0, at)))
      .then((found) => current && setSteps(definedSteps(found.document)))
      .catch(() => current && setSteps([])) // labels fall back to step ids; the result to the last finished step
    return () => {
      current = false
    }
  }, [pinned])

  // On an older run, point at the newest one for the same article.
  const [newest, setNewest] = useState<number | null>(null)
  const workflow = run?.workflow
  useEffect(() => {
    if (!workflow || articleId === null) return
    let current = true
    listWorkflowRuns(workflow, articleId)
      .then((runs) => current && setNewest(runs[0]?.id ?? null))
      .catch(() => {}) // only a hint
    return () => {
      current = false
    }
  }, [workflow, articleId])

  // The article's rules, for each draft's current review status: read again whenever a drafting step finishes.
  const [rules, setRules] = useState<Map<string, RuleDetail>>(new Map())
  const savedDrafts = run?.steps.filter((step) => step.step_id === 'save' && step.status === 'succeeded').length ?? 0
  const hasDrafts = run?.steps.some((step) => step.step_id === 'drafts') ?? false
  useEffect(() => {
    if (!hasDrafts || articleId === null) return
    let current = true
    listRules({ articleId })
      .then((list) => current && setRules(new Map(list.map((rule) => [rule.id, rule]))))
      .catch(() => {}) // the draft links still work; only the status is missing
    return () => {
      current = false
    }
  }, [hasDrafts, articleId, savedDrafts])

  // Jumps (tally counts, technique table links) land on an element that may only exist after switching views.
  const pendingTarget = useRef<string | null>(null)
  useEffect(() => {
    const target = pendingTarget.current && document.getElementById(pendingTarget.current)
    if (!target) return
    pendingTarget.current = null
    reveal(target)
  })
  function jump(event: MouseEvent<HTMLAnchorElement>, target: string) {
    followLink(event, () => {
      pendingTarget.current = target
      if (view !== 'behaviour') onViewChange('behaviour')
      else {
        const element = document.getElementById(target)
        if (element) {
          pendingTarget.current = null
          reveal(element)
        }
      }
    })
  }

  async function follow(next: Promise<WorkflowRun | null>) {
    const started = await next
    if (started) onOpenRun(started.id)
  }
  const retry = () => void follow(state.rerun())
  const checkAgain = () => run && articleId !== null && void follow(state.start(run.workflow, { article_id: articleId }))
  const runAgain = () => run && void follow(state.start(run.workflow, run.input, run.workflow_version))

  if (run === undefined) {
    return (
      <article className="page">
        <p className="muted">Loading run…</p>
      </article>
    )
  }
  if (run === null) {
    return (
      <article className="page">
        <h1>Coverage run #{id}</h1>
        <p className="banner banner-error" role="alert">
          {state.error ?? `Run #${id} could not be loaded.`}
        </p>
      </article>
    )
  }

  const title = articleTitle(run)
  const report = reportOf(run)
  const fixes = corrections(run)
  // The page reads the coverage report; other workflows get their steps and final output.
  const isCoverage = report !== undefined || run.workflow === COVERAGE_WORKFLOW
  const label = (stepId: string | null | undefined) => (isCoverage ? stepLabel(stepId).toLowerCase() : stepId ? `step ${stepId}` : 'the first step')
  const name = run.workflow_name || run.workflow
  const versionHref = definitionHref('workflow', run.workflow, { version: run.workflow_version })
  const trigger = queuedBy(run.trigger)
  const meta = [
    `run #${run.id}`,
    RUN_STATUS_TEXT[run.status],
    duration(run.started_at, run.finished_at),
    `${number(run.tokens_used)} of ${number(run.token_budget)} tokens`,
  ].filter(Boolean)

  return (
    <article className="page coverage-page">
      {back ? (
        <a className="back-link" href={back.href} onClick={(event) => onNavigate && followLink(event, () => onNavigate(back.href))}>
          ← {back.label}
        </a>
      ) : (
        articleId !== null && (
          <a className="back-link" href={`/articles/${articleId}`} onClick={(event) => followLink(event, () => onOpenArticle(articleId))}>
            ← {title}
          </a>
        )
      )}
      <header className="coverage-header">
        <div>
          <h1>{isCoverage ? `Coverage: ${title}` : name}</h1>
          {!isCoverage && articleId !== null && (
            <p className="run-subject">
              On{' '}
              <a href={`/articles/${articleId}`} onClick={(event) => followLink(event, () => onOpenArticle(articleId))}>
                article #{articleId}
                {(run.article_title || title !== `Article #${articleId}`) && ` · ${run.article_title || title}`} →
              </a>
              {onNavigate && (
                <>
                  {' · '}
                  <a
                    className="small"
                    href={`/workflow-runs?article=${articleId}`}
                    onClick={(event) => followLink(event, () => onNavigate(`/workflow-runs?article=${articleId}`))}
                  >
                    All runs on this article
                  </a>
                </>
              )}
            </p>
          )}
          <p className="muted small">
            <a href={versionHref} onClick={(event) => onNavigate && followLink(event, () => onNavigate(versionHref))}>
              {run.workflow} v{run.workflow_version}
            </a>
            {' · '}
            {meta.join(' · ')}
            {run.rerun_of !== null && (
              <>
                {' · '}
                <a href={`/workflow-runs/${run.rerun_of}`} onClick={(event) => followLink(event, () => onOpenRun(run.rerun_of!))}>
                  Re-run of #{run.rerun_of}
                </a>
              </>
            )}
            {trigger && (
              <>
                {' · '}
                {trigger.articleId !== null ? (
                  <a href={`/articles/${trigger.articleId}`} onClick={(event) => followLink(event, () => onOpenArticle(trigger.articleId!))}>
                    {trigger.text}
                  </a>
                ) : (
                  trigger.text
                )}
              </>
            )}
          </p>
        </div>
        <div className="coverage-actions">
          {/* a queued run, or one whose worker stopped, gets its Cancel button in the worker banner */}
          {run.status === 'running' && !state.workerGone && !run.cancel_requested && (
            <button type="button" className="secondary" onClick={state.cancel} disabled={state.busy}>
              Cancel run
            </button>
          )}
          {!active && isCoverage && articleId !== null && (
            <button type="button" className="secondary" onClick={checkAgain} disabled={state.busy}>
              Check again
            </button>
          )}
          {/* the assistant's runs are its replies: a new message goes through its page and its daily cap */}
          {!active && !isCoverage && run.workflow !== ASSISTANT_WORKFLOW && (
            <button type="button" className="secondary" onClick={runAgain} disabled={state.busy}>
              Run v{run.workflow_version} again
            </button>
          )}
        </div>
      </header>

      {newest !== null && newest > run.id && (
        <p className="banner banner-info">
          {isCoverage ? 'A newer coverage run exists:' : 'A newer run of this workflow on this article exists:'}{' '}
          <a href={`/workflow-runs/${newest}`} onClick={(event) => followLink(event, () => onOpenRun(newest))}>
            run #{newest} →
          </a>
        </p>
      )}
      {state.error && (
        <p className="banner banner-error" role="alert">
          {state.error}
        </p>
      )}
      <WorkerBanners
        status={run.status}
        step={label(run.current_step)}
        worker={state.worker}
        workerGone={state.workerGone}
        cancelling={state.busy}
        onCancel={state.cancel}
        afterCancel="resume it"
      />
      {run.status === 'running' && !state.workerGone && (isCoverage ? <RunProgress run={run} /> : <StepProgress run={run} />)}
      <OutcomeBanner run={run} report={report} busy={state.busy} onRetry={retry} superseded={newest !== null && newest > run.id} label={label} />

      {report && (
        <>
          <Tally report={report} onJump={jump} />
          {articleId !== null && <DraftsLine run={run} report={report} articleId={articleId} onOpenArticle={onOpenArticle} />}
          {(fixes.droppedQuotes.length > 0 || fixes.techniqueFixes > 0) && (
            <p className="muted small">
              {[
                fixes.droppedQuotes.length > 0 &&
                  `${plural(fixes.droppedQuotes.length, 'extracted behaviour was', 'extracted behaviours were')} dropped (quote not in the article)`,
                fixes.techniqueFixes > 0 && `${plural(fixes.techniqueFixes, 'technique id was', 'technique ids were')} corrected`,
              ]
                .filter(Boolean)
                .join(' and ')}
              . See Run details.
            </p>
          )}
          {report.behaviours.length === 0 ? (
            <p className="panel">
              {fixes.extracted
                ? `All ${plural(fixes.extracted, 'extracted behaviour')} were dropped: their quotes weren't found in the article.`
                : 'The article yielded no detectable behaviours, so there is nothing to check.'}
            </p>
          ) : (
            <>
              <div className="segmented" role="group" aria-label="Show coverage by">
                {(['behaviour', 'technique'] as const).map((candidate) => (
                  <button
                    key={candidate}
                    type="button"
                    aria-pressed={candidate === view}
                    className={candidate === view ? 'is-selected' : undefined}
                    onClick={() => onViewChange(candidate)}
                  >
                    By {candidate}
                  </button>
                ))}
              </div>
              {view === 'behaviour' ? (
                <ByBehaviour run={run} report={report} rules={rules} articleId={articleId} onOpenArticle={onOpenArticle} />
              ) : (
                <ByTechnique report={report} onJump={jump} />
              )}
            </>
          )}
        </>
      )}

      {!isCoverage && <OtherInputs input={run.input} />}
      {!isCoverage && <FinalOutput run={run} steps={steps} />}
      <RunSteps run={run} open={!report && !(isCoverage === false && resultOf(run, steps))} coverage={isCoverage} steps={steps} />
    </article>
  )
}

/** One top-level step of the run's workflow version: what it runs. */
interface DefinedStep {
  id: string
  type: string
  uses: string | null // the skill or tool
}

function definedSteps(document: Record<string, unknown>): DefinedStep[] {
  const steps = Array.isArray(document.steps) ? document.steps : []
  return steps.flatMap((step) => {
    if (typeof step !== 'object' || step === null) return []
    const { id, type, skill, tool } = step as Record<string, unknown>
    if (typeof id !== 'string') return []
    const uses = typeof skill === 'string' ? skill : typeof tool === 'string' ? tool : null
    return [{ id, type: typeof type === 'string' ? type : 'step', uses }]
  })
}

/** A finished run's result: its workflow's last step, when that step succeeded; never an earlier step's output. */
function resultOf(run: WorkflowRun, steps: DefinedStep[] | null): WorkflowStep | undefined {
  if (run.status !== 'succeeded' && run.status !== 'partially_succeeded') return undefined
  const lastId = steps && steps.length > 0 ? steps[steps.length - 1].id : undefined
  const top = run.steps.filter((step) => step.item_key === '')
  const last = lastId ? top.find((step) => step.step_id === lastId) : top.at(-1)
  // A for_each whose items partly failed is partially_succeeded; its output still lists every item's outcome.
  return last && (last.status === 'succeeded' || last.status === 'partially_succeeded') ? last : undefined
}

/** The run's inputs other than the article, which the subject line shows. */
function OtherInputs({ input }: { input: Record<string, unknown> }) {
  const others = Object.entries(input).filter(([key]) => key !== 'article_id')
  if (others.length === 0) return null
  return (
    <dl className="draft-approval-facts run-inputs" aria-label="Inputs">
      {others.map(([key, value]) => (
        <Fragment key={key}>
          <dt>
            <code>{key}</code>
          </dt>
          <dd>{typeof value === 'string' ? value : JSON.stringify(value)}</dd>
        </Fragment>
      ))}
    </dl>
  )
}

/** A run of a workflow other than the coverage check: its result, formatted by shape or as JSON. */
function FinalOutput({ run, steps }: { run: WorkflowRun; steps: DefinedStep[] | null }) {
  const [json, setJson] = useState(false)
  if (steps === null && run.workflow !== COVERAGE_WORKFLOW && run.steps.length > 0) return null // still loading
  const last = resultOf(run, steps)
  if (!last) return null
  const used = steps?.find((step) => step.id === last.step_id)?.uses
  const version = used ? run.skill_versions[used] : undefined
  return (
    <section className="panel run-result" aria-labelledby="final-output">
      <div className="run-result-header">
        <h2 id="final-output">Result</h2>
        <div className="segmented" role="group" aria-label="Show the result">
          {([false, true] as const).map((candidate) => (
            <button
              key={String(candidate)}
              type="button"
              aria-pressed={candidate === json}
              className={candidate === json ? 'is-selected' : undefined}
              onClick={() => setJson(candidate)}
            >
              {candidate ? 'JSON' : 'Formatted'}
            </button>
          ))}
        </div>
      </div>
      <p className="muted small">
        From step <code>{last.step_id}</code>
        {used && ` · ${version ? `skill ${used} v${version}` : used}`}
        {last.model && ` · ${last.model}`}
      </p>
      {json ? (
        <pre className="code-block code-block-wrap" aria-label="Result JSON">
          {JSON.stringify(last.output, null, 2)}
        </pre>
      ) : (
        <OutputView value={last.output} />
      )}
    </section>
  )
}

/** A running run of another workflow: the step it is on, by id. */
function StepProgress({ run }: { run: WorkflowRun }) {
  return (
    <div className="coverage-progress">
      <p role="status">
        {run.cancel_requested
          ? 'Cancelling after the current step…'
          : run.current_step
            ? `Running step ${run.current_step}…`
            : 'Running…'}
      </p>
    </div>
  )
}

function RunProgress({ run }: { run: WorkflowRun }) {
  const drafting = draftingProgress(run)
  const progress = drafting ?? judgingProgress(run)
  const doing = drafting ? 'Drafting rules: behaviour' : 'Judging behaviour'
  return (
    <div className="coverage-progress">
      <p role="status">
        {run.cancel_requested
          ? 'Cancelling after the current step…'
          : progress
            ? `${doing} ${Math.min(progress.done + 1, progress.total)} of ${progress.total}`
            : `${stepLabel(run.current_step)}…`}
      </p>
      {progress && progress.total > 0 && (
        <progress max={progress.total} value={progress.done} aria-label={drafting ? 'Behaviours drafted' : 'Behaviours judged'}>
          {progress.done} of {progress.total}
        </progress>
      )}
      <p className="muted small">
        {drafting ? 'Gaps get a draft rule each, for review.' : 'Verdicts appear when the report step finishes.'}
      </p>
    </div>
  )
}

/** What happened to a finished run that didn't simply succeed, and how to carry on. */
function OutcomeBanner({
  run,
  report,
  busy,
  onRetry,
  superseded,
  label,
}: {
  run: WorkflowRun
  report: CoverageReport | undefined
  busy: boolean
  onRetry: () => void
  superseded: boolean // a newer run exists: carry on from there (the API re-runs a run only once)
  label: (stepId: string | null | undefined) => string // coverage's step names, or "step <id>" elsewhere
}) {
  const reuse = superseded ? 'Continue from the newer run.' : 'Finished steps are reused, so they cost no tokens.'
  const retryButton = (label: string) =>
    !superseded && (
      <button type="button" onClick={onRetry} disabled={busy}>
        {label}
      </button>
    )
  if (run.status === 'partially_succeeded') {
    const missing = report?.counts.not_assessed ?? 0
    const total = report?.behaviours.length ?? 0
    const unsaved = report
      ? report.behaviours.filter((behaviour) => draftFor(run, report, behaviour.index)?.kind === 'failed').length
      : 0
    return (
      <div className="banner banner-info coverage-outcome" role="status">
        <p>
          {missing > 0 &&
            `${missing} of ${plural(total, 'behaviour')} ${missing === 1 ? 'was' : 'were'} not assessed because judging failed. `}
          {unsaved > 0 && `${plural(unsaved, 'gap')} got no draft rule because drafting failed. `}
          {missing === 0 && unsaved === 0 && 'Some steps failed. '}
          {reuse}
        </p>
        {retryButton('Retry failed steps')}
      </div>
    )
  }
  if (run.status === 'failed') {
    return (
      <div className="banner banner-error coverage-outcome" role="alert">
        <p>
          Stopped at {label(stoppedAt(run))}. {run.error} {reuse}
        </p>
        {retryButton('Retry failed steps')}
      </div>
    )
  }
  if (run.status === 'cancelled') {
    return (
      <div className="banner banner-info coverage-outcome" role="status">
        <p>
          {run.error ?? 'Cancelled.'} Resume runs the remaining steps. {reuse}
        </p>
        {retryButton('Resume')}
      </div>
    )
  }
  return null
}

function Tally({ report, onJump }: { report: CoverageReport; onJump: (event: MouseEvent<HTMLAnchorElement>, target: string) => void }) {
  const { counts } = report
  const count = (verdict: CoverageVerdict) =>
    counts[verdict] > 0 ? (
      <a href={`#verdict-${verdict}`} onClick={(event) => onJump(event, `verdict-${verdict}`)}>
        {counts[verdict]} {VERDICT_TEXT[verdict].toLowerCase()}
      </a>
    ) : (
      <span>
        {counts[verdict]} {VERDICT_TEXT[verdict].toLowerCase()}
      </span>
    )
  return (
    <div className="coverage-tally">
      <p className="tally-main">
        {count('not_covered')} · {count('partially_covered')}
      </p>
      <p className="muted">
        of {plural(report.behaviours.length, 'behaviour')} · {count('covered')}
        {counts.not_assessed > 0 && <> · {count('not_assessed')}</>}
      </p>
    </div>
  )
}

/** How many gaps got a draft rule, and where to review them. */
function DraftsLine({
  run,
  report,
  articleId,
  onOpenArticle,
}: {
  run: WorkflowRun
  report: CoverageReport
  articleId: number
  onOpenArticle: OpenArticle
}) {
  const drafts = report.behaviours.map((behaviour) => draftFor(run, report, behaviour.index)).filter((draft) => draft !== null)
  const saved = drafts.filter((draft) => draft.kind === 'saved').length
  if (drafts.length === 0 || drafts.every((draft) => draft.kind === 'drafting')) return null
  return (
    <p className="muted small">
      {saved === 0 ? 'No gap got a draft rule.' : `${plural(saved, 'gap')} of ${drafts.length} got a draft rule. `}
      {saved > 0 && (
        <a href={`/articles/${articleId}?view=rules`} onClick={(event) => followLink(event, () => onOpenArticle(articleId, 'rules'))}>
          Review the article's rules →
        </a>
      )}
    </p>
  )
}

function ByBehaviour({
  run,
  report,
  rules,
  articleId,
  onOpenArticle,
}: {
  run: WorkflowRun
  report: CoverageReport
  rules: Map<string, RuleDetail>
  articleId: number | null
  onOpenArticle: OpenArticle
}) {
  return (
    <>
      {groupByVerdict(report.behaviours).map(([verdict, behaviours]) => (
        <section key={verdict} className="verdict-group" aria-labelledby={`verdict-${verdict}`}>
          <h3 id={`verdict-${verdict}`} tabIndex={-1}>
            {VERDICT_TEXT[verdict]} ({behaviours.length})
          </h3>
          <ol className="queue-list behaviour-list">
            {behaviours.map((behaviour) => (
              <BehaviourRow
                key={behaviour.index}
                behaviour={behaviour}
                candidates={candidatesFor(run, behaviour.index)}
                trace={judgeTraceFor(run, behaviour.index)}
                draft={
                  <Draft
                    state={draftFor(run, report, behaviour.index)}
                    rules={rules}
                    articleId={articleId}
                    onOpenArticle={onOpenArticle}
                  />
                }
              />
            ))}
          </ol>
        </section>
      ))}
    </>
  )
}

/** The rule drafted for a gap, with its review status; or why there is none. */
function Draft({
  state,
  rules,
  articleId,
  onOpenArticle,
}: {
  state: DraftState | null
  rules: Map<string, RuleDetail>
  articleId: number | null
  onOpenArticle: OpenArticle
}) {
  if (state === null) return null
  if (state.kind === 'drafting') return <p className="behaviour-draft muted">Drafting a rule…</p>
  if (state.kind === 'failed') return <p className="behaviour-draft warning">No draft rule: {state.error}</p>
  if (state.kind === 'invalid') {
    return (
      <p className="behaviour-draft warning">
        Draft not saved: its Sigma is invalid ({state.errors.join('; ')}).
      </p>
    )
  }
  const rule = rules.get(state.ruleId)
  const title = rule?.title ?? state.title ?? 'Draft rule'
  return (
    <p className="behaviour-draft">
      Draft:{' '}
      {articleId !== null ? (
        <a href={`/articles/${articleId}?view=rules`} onClick={(event) => followLink(event, () => onOpenArticle(articleId, 'rules'))}>
          {title}
        </a>
      ) : (
        title
      )}
      {rule && <> · {RULE_STATUS_LABELS[rule.status]}</>}
      {state.earlier && <span className="muted"> · drafted by an earlier run of this check</span>}
      {state.duplicateOf && <span className="muted"> · likely duplicate</span>}
    </p>
  )
}

function BehaviourRow({
  behaviour,
  candidates,
  trace,
  draft,
}: {
  behaviour: Behaviour
  candidates: Candidate[]
  trace: AgentTrace | null
  draft: ReactNode
}) {
  const [open, setOpen] = useState(false)
  const cited = new Set(behaviour.rules.map((rule) => rule.id))
  const others = candidates.filter((candidate) => !cited.has(candidate.id))
  const queries = new Map(candidates.map((candidate) => [candidate.id, candidate.query]))
  const detailId = `behaviour-${behaviour.index}-details`
  return (
    <li className="behaviour-row" id={`behaviour-${behaviour.index}`} tabIndex={-1}>
      <span className="behaviour-number muted">#{behaviour.index + 1}</span>
      <div className="behaviour-verdict">
        <VerdictBadge verdict={behaviour.verdict} />
        {behaviour.adjusted && <span className="behaviour-lowered">Verdict lowered</span>}
      </div>
      <div className="behaviour-main">
        <span className="behaviour-summary">{behaviour.summary}</span>
        {/* a lowered verdict says why it was lowered; the judge's own reason, now contradicted, is in Details */}
        {(behaviour.adjusted ?? behaviour.reason) && <span className="muted small">{behaviour.adjusted ?? behaviour.reason}</span>}
        {(behaviour.techniques.length > 0 || behaviour.platform) && (
          <ul className="chips" aria-label="Techniques and platform">
            {behaviour.techniques.map((technique) => (
              <li key={technique} className="chip">
                {technique}
              </li>
            ))}
            {behaviour.platform && <li className="chip chip-more">{behaviour.platform}</li>}
          </ul>
        )}
      </div>
      <div className="behaviour-rules small">
        {behaviour.rules.length > 0 ? (
          <ul>
            {behaviour.rules.map((rule) => (
              <li key={rule.id}>
                <code>{rule.id}</code> {rule.coverage} · {rule.title}
              </li>
            ))}
          </ul>
        ) : behaviour.verdict === 'not_assessed' ? null : behaviour.candidates > 0 ? (
          <span>Saw {plural(behaviour.candidates, 'rule')}, none would fire</span>
        ) : (
          <span>No catalog rules found</span>
        )}
        {draft}
      </div>
      <button
        type="button"
        className="link-button behaviour-toggle"
        aria-expanded={open}
        aria-controls={detailId}
        onClick={() => setOpen(!open)}
      >
        Details<span className="visually-hidden"> of behaviour {behaviour.index + 1}</span>
      </button>
      {open && (
        <div className="behaviour-detail" id={detailId}>
          <blockquote>{behaviour.quote}</blockquote>
          {behaviour.adjusted && (
            <p className="warning">
              Verdict lowered. The judge said: “{behaviour.reason}”
            </p>
          )}
          {behaviour.dropped_rules.length > 0 && (
            <p className="warning">
              The judge cited {behaviour.dropped_rules.join(', ')}, which it wasn't shown; ignored.
            </p>
          )}
          {behaviour.rules.length > 0 && (
            <>
              <h4>Cited rules</h4>
              <ul className="rule-reasons">
                {behaviour.rules.map((rule) => (
                  <li key={rule.id}>
                    <p>
                      <code>{rule.id}</code> {rule.title} <span className="muted">({rule.query_language}, {rule.coverage})</span>
                    </p>
                    <p className="muted">{rule.reason}</p>
                    <Query query={queries.get(rule.id)} />
                  </li>
                ))}
              </ul>
            </>
          )}
          {others.length > 0 && (
            <>
              <h4>Other rules it saw ({others.length})</h4>
              <ul className="rule-reasons">
                {others.map((candidate) => (
                  <li key={candidate.id}>
                    <p>
                      <code>{candidate.id}</code> {candidate.title}{' '}
                      <span className="muted">
                        ({candidate.query_language}, {RELATION[candidate.relation] ?? candidate.relation})
                      </span>
                    </p>
                    <Query query={candidate.query} />
                  </li>
                ))}
              </ul>
            </>
          )}
          {trace && <JudgeTrace trace={trace} />}
        </div>
      )}
    </li>
  )
}

/** An agent judge's tool calls, in order, with what came of each. */
function JudgeTrace({ trace }: { trace: AgentTrace }) {
  return (
    <>
      <h4>Judge's tool calls ({trace.calls.length})</h4>
      <AgentCalls trace={trace} label="Judge's tool calls" />
    </>
  )
}

function Query({ query }: { query: string | undefined }) {
  if (!query) return null
  return (
    <details>
      <summary>Show query</summary>
      <pre className="code-block">{query}</pre>
    </details>
  )
}

function ByTechnique({
  report,
  onJump,
}: {
  report: CoverageReport
  onJump: (event: MouseEvent<HTMLAnchorElement>, target: string) => void
}) {
  const ordered = groupByVerdict(report.techniques).flatMap(([, techniques]) => techniques)
  return (
    <table className="technique-table">
      <thead>
        <tr>
          <th scope="col">Technique</th>
          <th scope="col">Verdict</th>
          <th scope="col">Behaviours</th>
          <th scope="col">Rules</th>
          <th scope="col">Note</th>
        </tr>
      </thead>
      <tbody>
        {ordered.map((technique) => (
          <tr key={technique.id}>
            <th scope="row">
              <code>{technique.id}</code>
            </th>
            <td>
              <VerdictBadge verdict={technique.verdict} />
            </td>
            <td>
              {technique.behaviours.map((index, position) => (
                <span key={index}>
                  {position > 0 && ', '}
                  <a href={`#behaviour-${index}`} onClick={(event) => onJump(event, `behaviour-${index}`)}>
                    #{index + 1}
                  </a>
                </span>
              ))}
            </td>
            <td>{technique.rules.length > 0 ? technique.rules.join(', ') : <span className="muted">none</span>}</td>
            <td className="muted">{technique.unassessed > 0 ? `${technique.unassessed} not assessed` : ''}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

/** Another workflow's step summary: the sizes of its output's lists ("6 iocs"), if it has any. */
function genericSummary(step: WorkflowStep): string | null {
  if (step.status !== 'succeeded' && step.status !== 'partially_succeeded') return null
  const output = step.output
  if (typeof output !== 'object' || output === null || Array.isArray(output)) return null
  const lists = Object.entries(output).filter(([, value]) => Array.isArray(value)) as [string, unknown[]][]
  return lists.length > 0 ? lists.map(([key, value]) => `${value.length} ${key.replace(/_/g, ' ')}`).join(', ') : null
}

/** The run's top-level steps with what each produced; expanded when there is no report or result to show instead.
 * Coverage's steps are named in its own words; another workflow's by id and what each ran, with its output. */
function RunSteps({ run, open, coverage, steps: defined }: { run: WorkflowRun; open: boolean; coverage: boolean; steps: DefinedStep[] | null }) {
  const steps = run.steps.filter((step) => step.item_key === '')
  const fixes = corrections(run)
  const list = (
    <>
      {steps.length === 0 ? (
        <p className="muted">No step has started yet.</p>
      ) : (
        <ol className="run-steps">
          {steps.map((step) => {
            const summary = coverage ? stepSummary(step) : genericSummary(step)
            const model = stepModel(run, step)
            const took = duration(step.started_at, step.finished_at)
            const what = defined?.find((candidate) => candidate.id === step.step_id)
            const version = what?.uses ? run.skill_versions[what.uses] : undefined
            return (
              <li key={step.step_id}>
                <span className="run-step-name">
                  {coverage ? (
                    stepLabel(step.step_id)
                  ) : (
                    <>
                      <code>{step.step_id}</code>
                      {what?.uses && (
                        <span className="muted small">
                          {' '}
                          {what.type} {what.uses}
                          {version ? ` v${version}` : ''}
                        </span>
                      )}
                    </>
                  )}
                </span>
                <span className={`run-step-status status-${step.status}`}>{STEP_STATUS[step.status]}</span>
                <span className="muted small">
                  {[summary, model, stepTokens(run, step) > 0 && `${number(stepTokens(run, step))} tokens`, took,
                    step.reused_from !== null && `reused from run #${step.reused_from}`]
                    .filter(Boolean)
                    .join(' · ')}
                </span>
                {step.error && <span className="warning">{step.error}</span>}
                {!coverage && step.output !== null && step.output !== undefined && (
                  <details className="run-step-output">
                    <summary className="small">Show output</summary>
                    <OutputView value={step.output} />
                  </details>
                )}
              </li>
            )
          })}
        </ol>
      )}
      {(fixes.droppedQuotes.length > 0 || fixes.techniqueChanges.length > 0) && (
        <>
          {fixes.droppedQuotes.length > 0 && (
            <>
              <h4>Dropped: quote not found in the article</h4>
              <ul className="small">
                {fixes.droppedQuotes.map((item, index) => (
                  <li key={index}>
                    {item.summary} <span className="muted">“{item.quote}”</span>
                  </li>
                ))}
              </ul>
            </>
          )}
          {fixes.techniqueChanges.length > 0 && (
            <>
              <h4>Technique ids corrected</h4>
              <ul className="small">
                {fixes.techniqueChanges.map((change) => (
                  <li key={change}>{change}</li>
                ))}
              </ul>
            </>
          )}
        </>
      )}
      <p className="muted small">
        {[
          fixes.attackVersion && `ATT&CK ${fixes.attackVersion}`,
          ...Object.entries(run.skill_versions).map(([slug, version]) => `${slug} v${version}`),
          `started by ${run.started_by}`,
        ]
          .filter(Boolean)
          .join(' · ')}
      </p>
    </>
  )
  if (open) {
    return (
      <section className="panel run-details" aria-labelledby="run-steps-heading">
        <h2 id="run-steps-heading">Steps</h2>
        {list}
      </section>
    )
  }
  return (
    <details className="panel run-details">
      <summary>Run details</summary>
      {list}
    </details>
  )
}

