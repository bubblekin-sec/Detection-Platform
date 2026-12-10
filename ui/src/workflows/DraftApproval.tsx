import { useEffect, useState } from 'react'

import { listTools, type DefinitionKind, type ToolInfo } from '../api'
import { formatNumber } from '../format'
import { dataQueryHref } from '../routes'
import { scheduleDays, scheduleTimes, TIER_TEXT, triggerText, type SkillDoc, type TriggerDoc, type WorkflowDoc } from './definitions'
import { GraphBoundary } from './GraphBoundary'
import { SchemaFields } from './SchemaList'

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/**
 * Beside an assistant draft in the editor: what a person approves by saving it. A model wrote the draft, possibly
 * steered by text it read, so the facts that decide what it can do are spelled out here rather than left in the JSON.
 * Everything is read from the editor's current content, so it follows edits made before saving.
 *
 * `text` is the editor's JSON and `document` what it parses to (anything, or `{}` when it doesn't parse); `base` is
 * the latest saved version's document, null for a new definition.
 */
export function DraftApproval({
  kind,
  text,
  document,
  instructions,
  parses,
  base,
  latest,
}: {
  kind: DefinitionKind
  text: string
  document: unknown
  instructions: string
  parses: boolean
  base: unknown
  latest: number | null
}) {
  const readable = parses && isObject(document)
  if (kind === 'workflow') {
    return readable ? <TriggerChange document={document as WorkflowDoc} base={isObject(base) ? (base as WorkflowDoc) : null} latest={latest} /> : null
  }
  return (
    <section className="panel draft-approval" aria-labelledby="draft-approval-heading">
      <h2 id="draft-approval-heading">What saving approves</h2>
      {readable ? (
        <GraphBoundary resetKey={text} fallback="This can't be shown until each field has the right shape. Save lists what to fix.">
          <SkillApproval document={document as SkillDoc} instructions={instructions} replaces={latest} />
        </GraphBoundary>
      ) : (
        <p className="muted">This can't be shown until the JSON is an object that parses.</p>
      )}
    </section>
  )
}

/** The trigger when it starts runs without a person, else null (manual, missing, or not a trigger the engine knows). */
function selfStarting(document: WorkflowDoc | null): TriggerDoc | null {
  const trigger: unknown = document?.trigger
  return isObject(trigger) && (trigger.type === 'schedule' || trigger.type === 'new_article') ? (trigger as TriggerDoc) : null
}

/** The same trigger, however its fields are ordered or written ("07:00" or ["07:00"]; all seven days or none). */
function sameTrigger(a: TriggerDoc, b: TriggerDoc): boolean {
  const canonical = (trigger: TriggerDoc) =>
    trigger.type === 'schedule'
      ? JSON.stringify([trigger.type, scheduleTimes(trigger), scheduleDays(trigger) ?? null, sortedKeys(trigger.input ?? {})])
      : JSON.stringify(sortedKeys(trigger))
  return canonical(a) === canonical(b)
}

function sortedKeys(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(sortedKeys)
  if (!isObject(value)) return value
  return Object.fromEntries(Object.keys(value).sort().map((key) => [key, sortedKeys(value[key])]))
}

/**
 * Only the latest version's trigger is live, so saving a draft can switch a workflow on, change what starts it, or
 * switch it off. Says which; nothing when it is run by hand before and after.
 */
export function TriggerChange({ document, base, latest }: { document: WorkflowDoc; base: WorkflowDoc | null; latest: number | null }) {
  const next = selfStarting(document)
  const before = selfStarting(base)
  if (!next && !before) return null
  if (!next) {
    return (
      <div className="banner banner-info">
        <p className="warning">
          <strong>Saving this draft switches the workflow off.</strong> Version {latest} starts by itself (
          {triggerText(before ?? undefined)}) The draft runs only when someone starts it.
        </p>
      </div>
    )
  }
  if (before && sameTrigger(before, next)) {
    return (
      <p className="banner banner-info">
        This workflow already starts by itself, and saving keeps that. {triggerText(next)} Its runs use the saved version
        from then on.
      </p>
    )
  }
  const budget = isObject(document.limits) && typeof document.limits.token_budget === 'number' ? document.limits.token_budget : 100000
  return (
    <div className="banner banner-info">
      <p className="warning">
        <strong>{before ? 'Saving this draft changes what starts the workflow.' : 'Saving this draft switches it on.'}</strong>{' '}
        {triggerText(next)}
        {next.type === 'schedule' && ' If it runs today and a time has already passed, the run for the latest one starts as soon as a worker picks it up, unless it already ran for that time today.'}{' '}
        No one starts those runs. Each has a budget of {formatNumber(budget)} tokens, and the platform caps triggered runs
        a day. To try it by hand first, set Trigger to “Only when someone runs it” in the workflow's settings on the
        canvas before saving.
      </p>
    </div>
  )
}

function SkillApproval({ document, instructions, replaces }: { document: SkillDoc; instructions: string; replaces: number | null }) {
  const listed: unknown = document.allowed_tools
  const names = Array.isArray(listed) ? listed.filter((name): name is string => typeof name === 'string') : []
  const malformed = listed !== undefined && listed !== null && (!Array.isArray(listed) || names.length !== listed.length)
  const [tools, setTools] = useState<ToolInfo[] | null>(null)
  const [failedAttempt, setFailedAttempt] = useState<number | null>(null)
  const [attempt, setAttempt] = useState(0)
  const needsTools = names.length > 0

  // The registry is only needed for an agent skill, and it does not change while the editor is open.
  useEffect(() => {
    if (!needsTools) return
    let current = true
    listTools()
      .then((found) => current && setTools(found))
      .catch(() => current && setFailedAttempt(attempt))
    return () => {
      current = false
    }
  }, [needsTools, attempt])

  const toolsFailed = tools === null && failedAttempt === attempt
  const limits: NonNullable<SkillDoc['limits']> = isObject(document.limits) ? document.limits : {}
  const tierName = typeof document.model_tier === 'string' ? document.model_tier : 'strong'
  const tier = Object.hasOwn(TIER_TEXT, tierName) ? TIER_TEXT[tierName] : `unknown tier '${tierName}'`
  const output = formatNumber(typeof limits.max_output_tokens === 'number' ? limits.max_output_tokens : 8000)
  const turns = typeof limits.max_turns === 'number' ? limits.max_turns : null
  const stepTokens = typeof limits.max_step_tokens === 'number' ? limits.max_step_tokens : null
  return (
    <>
      <p className="muted small">
        {replaces === null
          ? 'Once saved, any workflow can use this skill.'
          : `Workflows that already use this skill run this version from their next run, including ones that start by themselves; version ${replaces}'s page lists them.`}{' '}
        This reads the editor below, so it follows your edits.
      </p>
      <dl className="draft-approval-facts">
        <dt>Model</dt>
        <dd>
          The {tier}, up to {output} output tokens{needsTools ? ' per turn' : ''}.
        </dd>
        <dt>Runs as</dt>
        <dd>
          {needsTools ? (
            <>
              An agent: the model decides which of its tools to call and when
              {turns !== null && stepTokens !== null ? (
                `, for up to ${turns} turns and ${formatNumber(stepTokens)} tokens a step.`
              ) : (
                <span className="warning">. It has no turn or token limit: saving will be refused.</span>
              )}
            </>
          ) : (
            'One model call. It calls no tools.'
          )}
          {malformed && <span className="warning"> allowed_tools is not a list of tool names: saving will be refused.</span>}
        </dd>
        {needsTools && (
          <>
            <dt>May call ({names.length})</dt>
            <dd>
              {toolsFailed && (
                <p className="warning draft-approval-unchecked" role="alert">
                  The tool list could not be loaded, so these names are unchecked.{' '}
                  <button type="button" className="link-button" onClick={() => setAttempt(attempt + 1)}>
                    Try again
                  </button>
                </p>
              )}
              <ul className="plain-list draft-approval-tools">
                {names.map((name, index) => {
                  const tool = tools?.find((candidate) => candidate.name === name)
                  return (
                    <li key={index}>
                      <code>{name}</code>{' '}
                      {tool ? (
                        <>
                          <span>{tool.description}</span>
                          {tool.data_query_version != null && (
                            <span className="muted">
                              {' '}
                              Saved data query, version {tool.data_query_version}:{' '}
                              <a href={dataQueryHref(name)} target="_blank" rel="noreferrer">what it reads and returns</a> (opens in a new tab).
                            </span>
                          )}
                          {!tool.for_agents && <span className="warning"> Not available to agents: saving will be refused.</span>}
                        </>
                      ) : tools ? (
                        <span className="warning">Not a registered tool: saving will be refused.</span>
                      ) : toolsFailed ? null : (
                        <span className="muted">Loading…</span>
                      )}
                    </li>
                  )
                })}
              </ul>
            </dd>
          </>
        )}
        <dt>Instructions</dt>
        <dd>
          {formatNumber(instructions.length)} characters, in the Instructions box below. The model follows them as written,
          so read them before saving.
        </dd>
      </dl>
      <div className="schema-columns">
        <section aria-labelledby="draft-approval-input">
          <h3 id="draft-approval-input">Input</h3>
          <SchemaFields schema={document.input_schema} />
        </section>
        <section aria-labelledby="draft-approval-output">
          <h3 id="draft-approval-output">Output</h3>
          <SchemaFields schema={document.output_schema} />
        </section>
      </div>
    </>
  )
}
