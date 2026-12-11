import { useEffect, useState, type ReactNode } from 'react'

import { describeError, getWorkflowStepInput, type WorkflowRun, type WorkflowStep, type WorkflowStepInput } from '../api'
import { formatNumber as number, plural } from '../format'
import { AgentCalls } from './AgentCalls'
import { corrections, duration, stepLabel, stepSummary } from './coverage'
import { comparedText, conditionText, skippedText, type StepDoc } from './definitions'
import { OutputView } from './OutputView'

const STEP_STATUS: Record<WorkflowStep['status'], string> = {
  running: 'Running',
  succeeded: 'Done',
  partially_succeeded: 'Done with errors',
  failed: 'Failed',
  skipped: 'Skipped',
}

/** A top-level step's result with, for a for_each, its items' steps. */
interface StepGroup {
  step: WorkflowStep
  inside: WorkflowStep[]
}

/** The run lists a for_each's item steps right after it, whichever step ids they have. */
function groupSteps(steps: WorkflowStep[]): StepGroup[] {
  const groups: StepGroup[] = []
  for (const step of steps) {
    if (step.item_key === '') groups.push({ step, inside: [] })
    else groups.at(-1)?.inside.push(step)
  }
  return groups
}

/** A for_each's items in order, each with the steps that started for it. */
function itemsOf(inside: WorkflowStep[]): [string, WorkflowStep[]][] {
  const items = new Map<string, WorkflowStep[]>()
  for (const step of inside) items.set(step.item_key, [...(items.get(step.item_key) ?? []), step])
  return [...items].sort(([a], [b]) => Number(a) - Number(b))
}

/** A step's summary from its output's shape: a for_each's item counts, else the sizes of its lists ("6 iocs"). */
function genericSummary(step: WorkflowStep, loop: boolean): string | null {
  if (step.status !== 'succeeded' && step.status !== 'partially_succeeded') return null
  const output = step.output
  if (typeof output !== 'object' || output === null || Array.isArray(output)) return null
  if (loop) {
    const { succeeded, failed } = output as { succeeded?: unknown; failed?: unknown }
    if (typeof succeeded === 'number' && typeof failed === 'number') {
      return `${plural(succeeded + failed, 'item')}${failed > 0 ? `, ${failed} failed` : ''}`
    }
  }
  const lists = Object.entries(output).filter(([, value]) => Array.isArray(value)) as [string, unknown[]][]
  return lists.length > 0 ? lists.map(([key, value]) => `${value.length} ${key.replace(/_/g, ' ')}`).join(', ') : null
}

/** A step's input, fetched when this first renders (an input never changes). Both undefined while loading. */
function useStepInput(runId: number, stepId: string, itemKey: string) {
  const [state, setState] = useState<{ given?: WorkflowStepInput; error?: string }>({})
  useEffect(() => {
    let current = true
    getWorkflowStepInput(runId, stepId, itemKey)
      .then((given) => current && setState({ given }))
      .catch((failure) => current && setState({ error: describeError(failure) }))
    return () => {
      current = false
    }
  }, [runId, stepId, itemKey])
  return state
}

/** Details whose content is rendered, and so fetched, only while open. `of` names the step for a screen reader. */
function Disclosure({ label, of, children }: { label: ReactNode; of?: string; children: () => ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <details className="run-step-output" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary className="small">
        {label}
        {of && <span className="visually-hidden"> of {of}</span>}
      </summary>
      {open && <div>{children()}</div>}
    </details>
  )
}

/** What the step received, as its workflow wired it, and the condition that let it run. */
function StepInputView({ runId, step, loop }: { runId: number; step: WorkflowStep; loop: boolean }) {
  const { given, error } = useStepInput(runId, step.step_id, step.item_key)
  if (error) return <p className="warning">Could not load the input: {error}</p>
  if (!given) return <p className="muted">Loading the input…</p>
  if (given.error) return <p className="warning">This input could not be worked out: {given.error}</p>
  return (
    <>
      {given.when?.held && <p className="small">Its condition held: {comparedText(given.when)}.</p>}
      {Object.keys(given.input ?? {}).length > 0 ? <OutputView value={given.input} /> : <p className="muted">No inputs.</p>}
      {!loop && <p className="muted small">As wired, before the step applied any defaults of its own.</p>}
    </>
  )
}

/** Why a skipped step did not run: its condition at once, then the value this run compared, fetched with the row. */
function SkippedReason({ runId, step, when }: { runId: number; step: WorkflowStep; when: StepDoc['when'] }) {
  const { given } = useStepInput(runId, step.step_id, step.item_key)
  const text = given?.when ? skippedText(given.when, when) : when ? `${conditionText(when)}.` : null
  return text && <p className="run-step-why small">{text}</p>
}

/** "Item 3 · 203.0.113.50 · Failed": the item compactly, an object by its first text field. Items are fetched text:
 * never markup. */
function itemText(item: unknown): string | null {
  if (item === undefined || item === null) return null
  const named = typeof item === 'object' && !Array.isArray(item) ? Object.values(item).find((value) => typeof value === 'string' && value) : undefined
  const text = typeof named === 'string' ? named : typeof item === 'string' ? item : JSON.stringify(item)
  return text.length > 100 ? `${text.slice(0, 99)}…` : text
}

function itemStatus(steps: WorkflowStep[], defined: StepDoc | undefined): string | null {
  if (steps.some((step) => step.status === 'failed')) return 'Failed'
  if (steps.some((step) => step.status === 'running')) return 'Running'
  if (!defined?.steps) return null
  return steps.length < defined.steps.length ? 'Not finished' : 'Done'
}

function LoopItems({ run, loop, name, inside, defined, coverage }: StepProps & { loop: WorkflowStep; name: string; inside: WorkflowStep[] }) {
  const { given } = useStepInput(run.id, loop.step_id, '') // only names the items; they list without it
  const items = Array.isArray(given?.input?.items) ? given.input.items : []
  return (
    <ol className="run-items" aria-label={`Items of ${name}`}>
      {itemsOf(inside).map(([key, steps]) => {
        const text = itemText(items[Number(key)])
        const status = itemStatus(steps, defined)
        return (
          <li key={key}>
            <Disclosure
              label={
                <>
                  Item {Number(key) + 1}
                  {text && <span className="muted"> · {text}</span>}
                  {status && <span className={status === 'Failed' ? 'status-failed' : 'muted'}> · {status}</span>}
                </>
              }
            >
              {() => (
                <ol className="run-steps">
                  {steps.map((step) => (
                    <StepRow
                      key={step.step_id}
                      run={run}
                      step={step}
                      inside={[]}
                      defined={defined?.steps?.find((candidate) => candidate.id === step.step_id)}
                      coverage={coverage}
                    />
                  ))}
                </ol>
              )}
            </Disclosure>
          </li>
        )
      })}
    </ol>
  )
}

interface StepProps {
  run: WorkflowRun
  defined: StepDoc | undefined // the step in the run's workflow version, once loaded
  coverage: boolean
}

/** One step: what it ran, how it ended and, on request, what it was given, called and returned. */
function StepRow({ run, step, inside, defined, coverage }: StepProps & { step: WorkflowStep; inside: WorkflowStep[] }) {
  const loop = defined?.type === 'for_each' || inside.length > 0
  const used = defined?.skill ?? defined?.tool
  const version = used ? run.skill_versions[used] : undefined
  const name = coverage ? stepLabel(step.step_id) : step.step_id
  const of = step.item_key === '' ? name : `${name}, item ${Number(step.item_key) + 1}`
  const tokens = inside.reduce((sum, sub) => sum + sub.tokens_used, step.tokens_used)
  const facts = [
    coverage ? stepSummary(step) : genericSummary(step, loop),
    step.model ?? inside.find((sub) => sub.model)?.model,
    tokens > 0 && `${number(tokens)} tokens`,
    duration(step.started_at, step.finished_at),
    step.reused_from !== null && `reused from run #${step.reused_from}`,
  ]
  return (
    <li>
      <span className="run-step-name">
        {coverage ? name : <code>{name}</code>}
        {!coverage && used && (
          <span className="muted small">
            {' '}
            {defined?.type} {used}
            {version ? ` v${version}` : ''}
          </span>
        )}
      </span>
      <span className={`run-step-status status-${step.status}`}>{STEP_STATUS[step.status]}</span>
      <span className="muted small">{facts.filter(Boolean).join(' · ')}</span>
      {step.error && <span className="warning">{step.error}</span>}
      {step.status === 'skipped' ? (
        <SkippedReason runId={run.id} step={step} when={defined?.when} />
      ) : (
        <Disclosure label="Show input" of={of}>
          {() => <StepInputView runId={run.id} step={step} loop={loop} />}
        </Disclosure>
      )}
      {step.trace && (
        <Disclosure label={`Show tool calls (${step.trace.calls.length})`} of={of}>
          {() => step.trace && <AgentCalls trace={step.trace} label={`Tool calls of ${of}`} detailed />}
        </Disclosure>
      )}
      {inside.length > 0 && (
        <Disclosure label={`Show items (${itemsOf(inside).length})`} of={of}>
          {() => <LoopItems run={run} loop={step} name={of} inside={inside} defined={defined} coverage={coverage} />}
        </Disclosure>
      )}
      {step.output !== null && step.output !== undefined && (
        <Disclosure label="Show output" of={of}>
          {() => <OutputView value={step.output} />}
        </Disclosure>
      )}
    </li>
  )
}

/** The run's steps with what each was given and produced; open at first when there is no report or result to show
 * instead, then as the person leaves it, so a run that finishes while watched keeps what was opened. Coverage's steps
 * are named in its own words; another workflow's by id and what each ran. */
export function RunSteps({ run, open, coverage, steps: defined }: { run: WorkflowRun; open: boolean; coverage: boolean; steps: StepDoc[] | null }) {
  const [expanded, setExpanded] = useState(open)
  const groups = groupSteps(run.steps)
  const fixes = corrections(run)
  const list = (
    <>
      {groups.length === 0 ? (
        <p className="muted">No step has started yet.</p>
      ) : (
        <ol className="run-steps">
          {groups.map(({ step, inside }) => (
            <StepRow
              key={step.step_id}
              run={run}
              step={step}
              inside={inside}
              defined={defined?.find((candidate) => candidate.id === step.step_id)}
              coverage={coverage}
            />
          ))}
        </ol>
      )}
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
  return (
    <details className="panel run-details" open={expanded} onToggle={(event) => setExpanded(event.currentTarget.open)}>
      <summary>
        <h2 id="run-steps-heading">Steps</h2>
      </summary>
      {list}
    </details>
  )
}
