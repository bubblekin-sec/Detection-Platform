import { useId, useState, type ReactNode, type RefObject } from 'react'

import type { ToolInfo } from '../api'
import { formatNumber } from '../format'
import type { SkillDoc } from './definitions'
import { addField, uniqueField, type SourceField } from './schemaEdit'
import { SchemaEditor } from './SchemaEditor'
import { slugFrom, type SkillProblem } from './skillEdit'

const MAX_INSTRUCTIONS = 40_000 // workflow_engine/definitions.py
// A skill that may call tools must say how far it may go; a start for both limits.
const AGENT_LIMITS = { max_turns: 8, max_step_tokens: 100_000 }

/**
 * A skill as a form: what the model is told, what it takes and what it returns, then how it runs. Edits the document
 * itself, so anything the form has no control for (bounds, patterns) is kept, and the JSON shows the same thing.
 * `sources`: what earlier steps provide, when the skill is for a step on the canvas; taking one adds the input field with
 * its exact type and reports the reference that wires it.
 */
export function SkillForm({
  document,
  isNew,
  tools,
  problems,
  onChange,
  onRenameInput,
  sources = [],
  onTake,
  headingRef,
}: {
  document: SkillDoc
  isNew: boolean // the slug can still be chosen
  tools: ToolInfo[] | null // null: still loading, or they could not be loaded
  problems: SkillProblem[]
  onChange: (next: SkillDoc) => void
  onRenameInput?: (from: string, to: string) => void
  sources?: SourceField[]
  onTake?: (field: string, reference: string) => void
  headingRef?: RefObject<HTMLInputElement | null> // the first field
}) {
  const id = useId()
  const [filter, setFilter] = useState('')
  const set = (patch: Partial<SkillDoc>) => onChange({ ...document, ...patch })
  const limits = document.limits ?? {}
  const allowed = document.allowed_tools ?? []
  const instructions = document.instructions ?? ''
  const at = (...roots: string[]) =>
    problems.filter(({ path }) => path !== null && roots.some((root) => path === root || path.startsWith(`${root}.`)))
  const messages = (...roots: string[]) => {
    const found = at(...roots)
    return found.length === 0 ? null : (
      <ul className="inspector-messages" id={`${id}-${roots[0]}-problems`}>
        {found.map((problem, index) => (
          <li key={index} className="field-error">
            Problem: {roots.includes(problem.path!) ? '' : `${problem.path!.replace(/(^|\.)(properties|items)(?=\.)/g, '').replace(/^\w+_schema\.?/, '')}: `}
            {problem.message}
          </li>
        ))}
      </ul>
    )
  }
  const describedBy = (root: string) => (at(root).length > 0 ? `${id}-${root}-problems` : undefined)

  function chooseTool(name: string, chosen: boolean) {
    const next = chosen ? [...allowed, name] : allowed.filter((other) => other !== name)
    const { max_turns, max_step_tokens, ...rest } = limits
    set({
      allowed_tools: next,
      // Only a skill that calls tools may have these limits, and it must have both.
      limits: next.length === 0 ? rest : { ...rest, max_turns: max_turns ?? AGENT_LIMITS.max_turns, max_step_tokens: max_step_tokens ?? AGENT_LIMITS.max_step_tokens },
    })
  }

  function take(reference: string) {
    const source = sources.find((candidate) => candidate.reference === reference)
    if (!source) return
    const schema = document.input_schema ?? { type: 'object' }
    const name = uniqueField(schema, source.name)
    set({ input_schema: addField(schema, name, source.schema, !source.optional) })
    onTake?.(name, source.reference)
  }

  const number = (label: string, key: 'max_output_tokens' | 'max_turns' | 'max_step_tokens', fallback?: number, hint?: ReactNode) => (
    <div className="field">
      <label htmlFor={`${id}-${key}`}>{label}</label>
      <input
        id={`${id}-${key}`}
        type="number"
        min={1}
        value={limits[key] ?? fallback ?? ''}
        aria-describedby={describedBy(`limits.${key}`)}
        onChange={(event) => set({ limits: { ...limits, [key]: event.target.value === '' ? undefined : Number(event.target.value) } })}
      />
      {hint && <span className="muted small">{hint}</span>}
      {messages(`limits.${key}`)}
    </div>
  )

  const agentTools = (tools ?? []).filter((tool) => tool.for_agents)
  const needle = filter.trim().toLowerCase()
  const listed = agentTools.filter(
    (tool) => allowed.includes(tool.name) || !needle || `${tool.name} ${tool.description}`.toLowerCase().includes(needle),
  )
  return (
    <div className="skill-form">
      <div className="field">
        <label htmlFor={`${id}-name`}>Name</label>
        <input
          id={`${id}-name`}
          ref={headingRef}
          value={document.name ?? ''}
          aria-describedby={describedBy('name')}
          onChange={(event) => {
            const name = event.target.value
            const follows = isNew && (!document.slug || document.slug === slugFrom(document.name ?? ''))
            set({ name, ...(follows && { slug: slugFrom(name) }) })
          }}
        />
        {messages('name')}
      </div>
      {isNew ? (
        <div className="field">
          <label htmlFor={`${id}-slug`}>Slug</label>
          <input
            id={`${id}-slug`}
            className="code-input"
            value={document.slug ?? ''}
            aria-describedby={`${id}-slug-hint${at('slug').length ? ` ${id}-slug-problems` : ''}`}
            onChange={(event) => set({ slug: event.target.value })}
          />
          <span className="muted small" id={`${id}-slug-hint`}>
            What steps call it by. It can't change once saved.
          </span>
          {messages('slug')}
        </div>
      ) : (
        messages('slug')
      )}
      <div className="field">
        <label htmlFor={`${id}-instructions`}>Instructions</label>
        <textarea
          id={`${id}-instructions`}
          className="prose-input"
          rows={12}
          value={instructions}
          aria-describedby={`${id}-instructions-hint`}
          onChange={(event) => set({ instructions: event.target.value })}
        />
        <span className="muted small" id={`${id}-instructions-hint`}>
          What the model should do with its input, and what to return. {formatNumber(instructions.length)} of{' '}
          {formatNumber(MAX_INSTRUCTIONS)} characters.
        </span>
        {messages('instructions')}
      </div>

      <section aria-labelledby={`${id}-input`}>
        <h3 id={`${id}-input`}>What it takes</h3>
        {sources.length > 0 && (
          <div className="field">
            <label htmlFor={`${id}-take`}>Add from an earlier step</label>
            <select id={`${id}-take`} value="" onChange={(event) => take(event.target.value)}>
              <option value="">Choose a value to add and wire…</option>
              {sources.map((source) => (
                <option key={source.reference} value={source.reference}>
                  {source.label} ({source.type})
                </option>
              ))}
            </select>
          </div>
        )}
        <SchemaEditor
          schema={document.input_schema ?? { type: 'object' }}
          label="the input"
          onChange={(input_schema) => set({ input_schema })}
          onRename={onRenameInput}
        />
        {messages('input_schema')}
      </section>
      <section aria-labelledby={`${id}-output`}>
        <h3 id={`${id}-output`}>What it returns</h3>
        <SchemaEditor
          schema={document.output_schema ?? { type: 'object' }}
          label="the output"
          onChange={(output_schema) => set({ output_schema })}
        />
        {messages('output_schema')}
      </section>

      <div className="field">
        <label htmlFor={`${id}-tier`}>Model</label>
        <select
          id={`${id}-tier`}
          value={document.model_tier ?? 'strong'}
          onChange={(event) => set({ model_tier: event.target.value as SkillDoc['model_tier'] })}
        >
          <option value="fast">Fast: extraction and simple decisions</option>
          <option value="strong">Strong: judgement and writing</option>
        </select>
        {messages('model_tier')}
      </div>
      <details open={allowed.length > 0 || at('allowed_tools', 'limits', 'description').length > 0 || undefined}>
        <summary>Description, limits and tools{allowed.length > 0 && ` (${allowed.length} allowed)`}</summary>
        <div className="field">
          <label htmlFor={`${id}-description`}>Description</label>
          <input id={`${id}-description`} value={document.description ?? ''} onChange={(event) => set({ description: event.target.value })} />
          <span className="muted small">For people choosing a skill, and the assistant.</span>
          {messages('description')}
        </div>
        {number('Most output tokens', 'max_output_tokens', 8000)}
        <fieldset className="skill-tools">
          <legend>Tools the model may call</legend>
          <p className="muted small">
            Most skills need none. With tools, the model decides which to call and when, for up to the limits below, and
            the skill runs in an agent step.
          </p>
          {tools === null ? (
            <p className="muted small">The tool list isn't loaded.</p>
          ) : (
            <>
              <div className="field">
                <label htmlFor={`${id}-tools`}>Filter tools</label>
                <input id={`${id}-tools`} type="search" value={filter} onChange={(event) => setFilter(event.target.value)} />
              </div>
              <ul className="plain-list">
                {listed.map((tool) => (
                  <li key={tool.name}>
                    <label className="inline-label">
                      <input
                        type="checkbox"
                        checked={allowed.includes(tool.name)}
                        onChange={(event) => chooseTool(tool.name, event.target.checked)}
                      />{' '}
                      <code>{tool.name}</code>
                    </label>
                    <div className="muted small">{tool.description}</div>
                  </li>
                ))}
                {allowed
                  .filter((name) => !agentTools.some((tool) => tool.name === name))
                  .map((name) => (
                    <li key={name}>
                      <label className="inline-label">
                        <input type="checkbox" checked onChange={() => chooseTool(name, false)} /> <code>{name}</code>
                      </label>{' '}
                      <span className="warning small">Not a tool agents may call: saving will be refused.</span>
                    </li>
                  ))}
              </ul>
            </>
          )}
          {messages('allowed_tools')}
        </fieldset>
        {allowed.length > 0 && (
          <>
            {number('Most turns', 'max_turns', undefined, 'Model calls, the answer included.')}
            {number('Most tokens a step', 'max_step_tokens', undefined, 'Input and output of every turn together.')}
          </>
        )}
      </details>
    </div>
  )
}
