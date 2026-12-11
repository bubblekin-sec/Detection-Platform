import { useId, useState, type RefObject } from 'react'

import { accessWords, firstSentence, toolHref } from './access'
import { movesFor, nudge, placeOf, sourcesBefore, STEP_ID, type Place, type WiringNote } from './canvasEdit'
import {
  agentLimitsText,
  allSteps,
  KIND_TEXT,
  literalText,
  parseReference,
  TIER_TEXT,
  type ConditionDoc,
  type SkillDoc,
  type StepDoc,
  type WorkflowDoc,
  type WorkflowInputDoc,
} from './definitions'
import { fieldsOf, inputSchemaOf, resolve, typeText, type Catalog, type JsonSchema } from './schemaFields'
import { useDraft } from './useDraft'

/** A problem from the API, keyed to its step so it follows the step when the canvas moves it. */
export interface StepProblem {
  rest: string // the path inside the step: "input.candidates", "when.value", "id", or "" for the step itself
  message: string
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** The fields of a step the canvas can't edit because their JSON has the wrong shape (edit them as text instead). */
function misshapen(step: StepDoc): string[] {
  const odd: string[] = []
  if (step.input !== undefined && !isPlainObject(step.input)) odd.push('input')
  if (step.when !== undefined && (!isPlainObject(step.when) || typeof step.when.value !== 'string')) odd.push('when')
  if (step.type === 'for_each' && step.steps !== undefined && !Array.isArray(step.steps)) odd.push('steps')
  if (step.type === 'for_each' && step.items !== undefined && typeof step.items !== 'string') odd.push('items')
  return odd
}

export function StepInspector({
  document,
  id,
  catalog,
  problems,
  notes,
  headingRef,
  onChangeStep,
  onRename,
  onMove,
  onDelete,
  onSelect,
  onEditJson,
  onEditSkill,
}: {
  document: WorkflowDoc
  id: string
  catalog: Catalog
  problems: StepProblem[]
  notes: WiringNote[]
  headingRef: RefObject<HTMLHeadingElement | null>
  onChangeStep: (step: StepDoc, message: string) => void
  onRename: (to: string) => void
  onMove: (slot: Place) => void
  onDelete: () => void
  onSelect: (id: string | null) => void
  onEditJson: () => void
  onEditSkill: (slug: string) => void // in the form beside the canvas
}) {
  const step = allSteps(document).find((candidate) => candidate.id === id)!
  const at = placeOf(document, id)!
  const siblings = at.parent === null ? (document.steps ?? []) : (document.steps?.find((s) => s.id === at.parent)?.steps ?? [])
  const where = at.parent === null ? `Step ${at.index + 1} of ${siblings.length}` : `In ${at.parent}, ${at.index + 1} of ${siblings.length}`
  const odd = misshapen(step)
  const sources = { ...sourcesBefore(document, id), loop: at.parent }
  const fieldProblems = (prefix: string) => problems.filter((p) => p.rest === prefix || p.rest.startsWith(`${prefix}.`))
  const fieldNotes = (field: string) => notes.filter((note) => note.field === field)
  const inputSchema = inputSchemaOf(step, catalog)
  const resolvedInput = inputSchema ? resolve(inputSchema, inputSchema) : null
  const declared = Object.keys(resolvedInput?.properties ?? {})
  const required = new Set(resolvedInput?.required ?? [])
  const known = new Set(['id', 'type', 'tool', 'skill', 'when', 'items', 'max_items', 'steps'])
  const inputPrefixes = new Set([...declared, ...Object.keys(isPlainObject(step.input) ? step.input : {})].map((name) => `input.${name}`))
  const general = problems.filter(
    (p) => !known.has(p.rest.split('.')[0]) && !inputPrefixes.has(p.rest.split('.').slice(0, 2).join('.')),
  )
  const moves = movesFor(document, id)
  const up = nudge(document, id, -1)
  const down = nudge(document, id, 1)

  const set = (patch: Partial<StepDoc>, message: string) => {
    const next: StepDoc = { ...step, ...patch }
    for (const [field, value] of Object.entries(patch)) if (value === undefined) delete next[field as keyof StepDoc]
    onChangeStep(next, message)
  }
  const setInput = (name: string, value: unknown) => {
    const input = { ...(step.input ?? {}) }
    if (value === undefined) delete input[name]
    else input[name] = value
    set({ input }, value === undefined ? `Unwired ${id}'s ${name}.` : `Wired ${id}'s ${name}.`)
  }

  return (
    <section className="panel canvas-inspector" aria-labelledby="inspector-heading">
      <h2 id="inspector-heading" tabIndex={-1} ref={headingRef}>
        {KIND_TEXT[step.type] ?? step.type} step <code>{id}</code>
      </h2>
      <p className="muted small">
        {where}.{' '}
        <button
          type="button"
          className="link-button"
          onClick={() => (globalThis.document.querySelector(`.react-flow__node[data-id="${CSS.escape(id)}"]`) as HTMLElement | null)?.focus()}
        >
          Back to the step in the canvas
        </button>
      </p>
      {general.length > 0 && <Messages problems={general} />}
      {odd.length > 0 && (
        <p className="banner banner-info">
          This step's JSON has a shape the canvas can't edit: {odd.join(', ')}.{' '}
          <button type="button" className="link-button" onClick={onEditJson}>
            Edit it in the JSON view
          </button>
        </p>
      )}

      <div className="inspector-actions">
        <button type="button" className="secondary" disabled={!up} onClick={() => up && onMove(up)}>
          Move up
        </button>
        <button type="button" className="secondary" disabled={!down} onClick={() => down && onMove(down)}>
          Move down
        </button>
        <label className="inline-label">
          Move to{' '}
          <select
            value=""
            onChange={(event) => {
              const slot = moves[Number(event.target.value)]
              if (slot) onMove(slot.place)
            }}
          >
            <option value="">Choose a place…</option>
            {moves.map((slot, index) => (
              <option key={slot.label} value={index}>
                {slot.label}
              </option>
            ))}
          </select>
        </label>
        <button type="button" className="secondary danger" onClick={onDelete}>
          Delete
        </button>
      </div>

      <IdField id={id} document={document} problems={fieldProblems('id')} onRename={onRename} />

      {step.type === 'tool' && (
        <ToolField step={step} catalog={catalog} problems={fieldProblems('tool')} onChange={(tool, input, dropped) =>
          set({ tool, input }, dropped.length ? `Changed ${id} to ${tool}; dropped ${dropped.join(', ')}, which it doesn't take.` : `Changed ${id} to ${tool}.`)
        } />
      )}
      {(step.type === 'skill' || step.type === 'agent') && (
        <SkillField step={step} catalog={catalog} onEdit={onEditSkill} problems={fieldProblems('skill')} onChange={(skill) => set({ skill }, `Changed ${id} to ${skill}.`)} />
      )}

      {step.type === 'for_each' && !odd.includes('items') && (
        <>
          <h3>Items</h3>
          <SourcePicker
            legend="items"
            hint="The list to run the sub-steps for, one item at a time."
            value={step.items === '' ? undefined : step.items}
            expects={{ type: 'array' }}
            referencesOnly
            document={document}
            sources={sources}
            catalog={catalog}
            problems={fieldProblems('items')}
            notes={fieldNotes('items')}
            onChange={(value) => set({ items: typeof value === 'string' ? value : '' }, `Changed what ${id} runs over.`)}
          />
          <NumberField
            label="Up to (items)"
            value={step.max_items ?? 50}
            problems={fieldProblems('max_items')}
            onChange={(max_items) => set({ max_items }, `${id} now takes up to ${max_items} items.`)}
          />
          <h3>Sub-steps</h3>
          {(step.steps ?? []).length === 0 ? (
            <p className="muted small">None yet: add one with a + inside the loop. A for_each needs at least one.</p>
          ) : (
            <ol className="inspector-substeps">
              {(Array.isArray(step.steps) ? step.steps : []).map((sub) => (
                <li key={sub.id}>
                  <button type="button" className="link-button" onClick={() => onSelect(sub.id)}>
                    {sub.id}
                  </button>{' '}
                  <span className="muted small">{KIND_TEXT[sub.type] ?? sub.type}</span>
                </li>
              ))}
            </ol>
          )}
        </>
      )}

      {step.type !== 'for_each' && !odd.includes('input') && (
        <>
          <h3>Inputs</h3>
          {inputSchema === null && (
            <p className="muted small">
              {step.type === 'tool' ? `The tool ${step.tool ?? ''}` : `The skill ${step.skill ?? ''}`} isn't known here, so its inputs
              are shown as written.
            </p>
          )}
          {[...declared].sort((a, b) => Number(required.has(b)) - Number(required.has(a))).map((name) => {
            const schema = resolve(resolvedInput!.properties![name], inputSchema!)
            return (
              <SourcePicker
                key={name}
                legend={name}
                required={required.has(name)}
                hint={schema.description}
                expects={schema}
                value={step.input?.[name]}
                document={document}
                sources={sources}
                catalog={catalog}
                problems={fieldProblems(`input.${name}`)}
                notes={fieldNotes(`input.${name}`)}
                onChange={(value) => setInput(name, value)}
              />
            )
          })}
          {Object.keys(step.input ?? {})
            .filter((name) => inputSchema === null || !declared.includes(name))
            .map((name) =>
              inputSchema === null ? (
                <SourcePicker
                  key={name}
                  legend={name}
                  expects={null}
                  value={step.input?.[name]}
                  document={document}
                  sources={sources}
                  catalog={catalog}
                  problems={fieldProblems(`input.${name}`)}
                  notes={fieldNotes(`input.${name}`)}
                  onChange={(value) => setInput(name, value)}
                />
              ) : (
                <div key={name} className="source-row is-extra">
                  <p>
                    <code>{name}</code> is not an input of {step.tool ?? step.skill}.{' '}
                    <button type="button" className="link-button" onClick={() => setInput(name, undefined)}>
                      Remove {name}
                    </button>
                  </p>
                  <Messages problems={fieldProblems(`input.${name}`)} />
                </div>
              ),
            )}
          {!odd.includes('when') && (
            <WhenField step={step} document={document} sources={sources} catalog={catalog} problems={fieldProblems('when')} notes={fieldNotes('when')}
              onChange={(when, message) => set({ when }, message)} />
          )}
        </>
      )}
    </section>
  )
}

function Messages({ problems, notes = [] }: { problems: StepProblem[]; notes?: WiringNote[] }) {
  if (problems.length === 0 && notes.length === 0) return null
  return (
    <ul className="inspector-messages">
      {problems.map((problem, index) => (
        <li key={`p${index}`} className="field-error">
          <strong>Problem:</strong> {problem.message}
        </li>
      ))}
      {notes.map((note, index) => (
        <li key={`n${index}`} className="inspector-note">
          <strong>Check:</strong> {note.text}
        </li>
      ))}
    </ul>
  )
}

function IdField({ id, document, problems, onRename }: { id: string; document: WorkflowDoc; problems: StepProblem[]; onRename: (to: string) => void }) {
  const [draft, setDraft] = useState(id)
  const [error, setError] = useState<string | null>(null)
  const inputId = useId()
  const apply = () => {
    const next = draft.trim()
    if (next === id) return setError(null)
    if (!STEP_ID.test(next)) return setError('Use a-z, 0-9 and _, starting with a letter (at most 63).')
    if (allSteps(document).some((step) => step.id === next)) return setError(`'${next}' is already a step.`)
    setError(null)
    onRename(next)
  }
  return (
    <div className="field">
      <label htmlFor={inputId}>Id</label>
      <input
        id={inputId}
        value={draft}
        spellCheck={false}
        aria-invalid={error || problems.length ? true : undefined}
        aria-describedby={`${inputId}-hint`}
        onChange={(event) => setDraft(event.target.value)}
        onBlur={apply}
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            event.preventDefault()
            apply()
          }
        }}
      />
      <p id={`${inputId}-hint`} className="muted small">
        a-z, 0-9 and _, starting with a letter. Renaming updates every reference to it.
      </p>
      {error && <p className="field-error">{error}</p>}
      <Messages problems={problems} />
    </div>
  )
}

function ToolField({ step, catalog, problems, onChange }: {
  step: StepDoc
  catalog: Catalog
  problems: StepProblem[]
  onChange: (tool: string, input: Record<string, unknown>, dropped: string[]) => void
}) {
  const inputId = useId()
  const tool = step.tool ? catalog.tools.get(step.tool) : undefined
  return (
    <div className="field">
      <label htmlFor={inputId}>Tool</label>
      <select
        id={inputId}
        value={step.tool ?? ''}
        onChange={(event) => {
          const chosen = catalog.tools.get(event.target.value)
          const takes = new Set(Object.keys(resolve(chosen?.input_schema as JsonSchema, chosen?.input_schema as JsonSchema).properties ?? {}))
          const input = Object.fromEntries(Object.entries(step.input ?? {}).filter(([name]) => takes.has(name)))
          onChange(event.target.value, input, Object.keys(step.input ?? {}).filter((name) => !takes.has(name)))
        }}
      >
        {!tool && <option value={step.tool ?? ''}>{step.tool || 'Choose a tool…'}</option>}
        {[...catalog.tools.values()].map((candidate) => (
          <option key={candidate.name} value={candidate.name}>
            {candidate.name}
          </option>
        ))}
      </select>
      {tool && <p className="muted small">{tool.description}</p>}
      {tool && accessWords(tool.access) && (
        <p className="small">
          {accessWords(tool.access)!.label}. {accessWords(tool.access)!.sentence}{' '}
          <a href={toolHref(tool)} target="_blank" rel="noreferrer">
            About this tool
          </a>{' '}
          <span className="muted">(opens in a new tab)</span>
        </p>
      )}
      <Messages problems={problems} />
    </div>
  )
}

function SkillField({ step, catalog, problems, onChange, onEdit }: { step: StepDoc; catalog: Catalog; problems: StepProblem[]; onChange: (skill: string) => void; onEdit: (slug: string) => void }) {
  const inputId = useId()
  // The server's rule: an agent step runs a skill that lists tools, a skill step one that lists none.
  const choices = catalog.skills.filter((skill) => (step.type === 'agent') === Boolean(skill.allowed_tools?.length))
  const current = catalog.skills.find((skill) => skill.slug === step.skill)
  return (
    <div className="field">
      <label htmlFor={inputId}>{step.type === 'agent' ? 'Agent skill' : 'Skill'}</label>
      <select id={inputId} value={step.skill ?? ''} onChange={(event) => onChange(event.target.value)}>
        {!choices.some((skill) => skill.slug === step.skill) && <option value={step.skill ?? ''}>{step.skill || 'Choose a skill…'}</option>}
        {choices.map((skill) => (
          <option key={skill.slug} value={skill.slug}>
            {skill.slug}
          </option>
        ))}
      </select>
      {current && (
        <p className="muted small">
          {current.description} {current.model_tier ? `· ${TIER_TEXT[current.model_tier]}` : ''}
          {step.type === 'agent' ? ` · ${agentLimitsText(current)}` : ''}{' '}
          <button type="button" className="link-button" onClick={() => onEdit(current.slug)}>
            Edit skill
          </button>
        </p>
      )}
      {step.skill && <SkillInstructions document={catalog.skillDoc(step.skill)} />}
      {step.type === 'agent' && step.skill && <AgentTools document={catalog.skillDoc(step.skill)} catalog={catalog} />}
      <Messages problems={problems} />
    </div>
  )
}

/** What the skill tells the model, closed until asked for. */
function SkillInstructions({ document }: { document: SkillDoc | undefined }) {
  const words = document?.instructions?.trim().split(/\s+/).filter(Boolean).length ?? 0
  return (
    <details className="inspector-instructions">
      <summary className="small">{document ? `Instructions · ${words} word${words === 1 ? '' : 's'}` : 'Instructions'}</summary>
      {document ? <p className="skill-instructions small">{document.instructions || 'None.'}</p> : <p className="muted small">Loading the skill…</p>}
    </details>
  )
}

/** The tools an agent skill may call, each with what it touches, and its limits. */
function AgentTools({ document, catalog }: { document: SkillDoc | undefined; catalog: Catalog }) {
  if (!document) return null
  const names = document.allowed_tools ?? []
  const { max_turns: turns, max_step_tokens: tokens } = document.limits ?? {}
  return (
    <div className="agent-tools">
      <h4>Tools it may call ({names.length})</h4>
      <ul className="plain-list">
        {names.map((name) => {
          const tool = catalog.tools.get(name)
          return (
            <li key={name}>
              {tool ? (
                <>
                  <a href={toolHref(tool)} target="_blank" rel="noreferrer">
                    <code>{name}</code>
                  </a>
                  {accessWords(tool.access) && <span className="muted"> · {accessWords(tool.access)!.label}</span>}
                  <div className="muted small">{firstSentence(tool.description)}</div>
                </>
              ) : (
                <>
                  <code>{name}</code> <span className="field-error">Not a tool here: saving the skill is refused.</span>
                </>
              )}
            </li>
          )
        })}
      </ul>
      {turns || tokens ? (
        <p className="muted small">
          Up to {[turns && `${turns} turns`, tokens && `${tokens.toLocaleString('en-US')} tokens`].filter(Boolean).join(' and ')}.
        </p>
      ) : null}
      {names.length > 0 && <p className="muted small">Tool links open in a new tab.</p>}
    </div>
  )
}

function NumberField({ label, value, problems, onChange }: { label: string; value: number; problems: StepProblem[]; onChange: (value: number) => void }) {
  const inputId = useId()
  const [draft, setDraft] = useDraft(String(value))
  const apply = () => {
    const next = Number(draft)
    if (Number.isInteger(next) && next >= 1 && next !== value) onChange(next)
    else setDraft(String(value))
  }
  return (
    <div className="field">
      <label htmlFor={inputId}>{label}</label>
      <input id={inputId} type="number" min={1} value={draft} onChange={(event) => setDraft(event.target.value)} onBlur={apply}
        onKeyDown={(event) => event.key === 'Enter' && apply()} />
      <Messages problems={problems} />
    </div>
  )
}

type Sources = { steps: string[]; item: boolean; loop: string | null } // loop: the for_each holding the step

/** A literal as JSON text for its editor, and back ("$5" is written "$$5" so it isn't read as a reference). */
function escapeLiteral(value: string): string {
  return value.startsWith('$') ? `$${value}` : value
}
function unescapeLiteral(value: string): string {
  return value.startsWith('$$') ? value.slice(1) : value
}

function literalDefault(expects: JsonSchema | null): unknown {
  const type = expects ? typeText(expects) : 'string'
  if (type === 'integer' || type === 'number') return 0
  if (type === 'boolean') return false
  if (type === 'array') return []
  if (type === 'object') return {}
  return ''
}

/** Where a value comes from: a run input, the loop item, an earlier step's output, a literal, or none. */
function modeOf(value: unknown): string {
  if (value === undefined) return ''
  const reference = parseReference(value)
  if (!reference) return typeof value === 'string' && value.startsWith('$') && !value.startsWith('$$') ? 'text' : 'literal'
  if (reference.root === 'input') return reference.path.length === 1 ? `input:${reference.path[0]}` : 'text'
  if (reference.root === 'item') return 'item'
  return `step:${reference.stepId}`
}

/**
 * The source picker: one input (or a `when` value, or a for_each's items). Source, then the field of that source's
 * output where its schema says what is there; a literal edited by its type; or the raw value as text.
 */
function SourcePicker({
  legend,
  hint,
  required = false,
  value,
  expects,
  referencesOnly = false,
  document,
  sources,
  catalog,
  problems,
  notes,
  onChange,
}: {
  legend: string
  hint?: string
  required?: boolean
  value: unknown
  expects: JsonSchema | null
  referencesOnly?: boolean
  document: WorkflowDoc
  sources: Sources
  catalog: Catalog
  problems: StepProblem[]
  notes: WiringNote[]
  onChange: (value: unknown) => void
}) {
  const [asText, setAsText] = useState(false)
  const baseId = useId()
  const mode = asText ? 'text' : modeOf(value)
  const reference = parseReference(value)
  const inputs: WorkflowInputDoc[] = Array.isArray(document.inputs) ? document.inputs : []
  const stepSource = mode.startsWith('step:') ? mode.slice(5) : null
  const unreachable = stepSource !== null && !sources.steps.includes(stepSource)
  const expectsType = expects ? typeText(expects) : null

  const choose = (next: string) => {
    setAsText(next === 'text')
    if (next === 'text') return
    if (next === '') onChange(undefined)
    else if (next.startsWith('input:')) onChange(`$input.${next.slice(6)}`)
    else if (next === 'item') onChange('$item')
    else if (next.startsWith('step:')) onChange(`$steps.${next.slice(5)}.output`)
    else if (next === 'literal') onChange(literalDefault(expects))
  }

  const schema = stepSource ? catalog.outputOf(stepSource) : mode === 'item' && sources.loop ? catalog.itemOf(sources.loop) : null
  const fields = schema ? fieldsOf(schema) : null
  const path = reference && reference.root !== 'input' ? reference.path.join('.') : ''
  const setPath = (next: string) => {
    const tail = next ? `.${next}` : ''
    onChange(stepSource ? `$steps.${stepSource}.output${tail}` : `$item${tail}`)
  }

  return (
    <fieldset className="source-row">
      <legend>
        <code>{legend}</code>
        {/* Comma-led: an accessible name joins these parts without the spaces between elements. */}
        {required && <span className="muted small">, required</span>}
        {expectsType && <span className="muted small">, {expectsType}</span>}
      </legend>
      {hint && <p className="muted small">{hint}</p>}
      <div className="source-controls">
        <label>
          Source{' '}
          <select value={mode} onChange={(event) => choose(event.target.value)}>
            <option value="">Not wired</option>
            {inputs.length > 0 && (
              <optgroup label="Run input">
                {inputs.map((input) => (
                  <option key={input.name} value={`input:${input.name}`}>
                    {input.name} · {input.type}
                  </option>
                ))}
              </optgroup>
            )}
            {(sources.item || mode === 'item') && (
              <optgroup label="This item">
                <option value="item">$item{sources.item ? '' : ' (outside a for_each here)'}</option>
              </optgroup>
            )}
            {(sources.steps.length > 0 || unreachable) && (
              <optgroup label="Earlier steps">
                {sources.steps.map((source) => (
                  <option key={source} value={`step:${source}`}>
                    {source}
                  </option>
                ))}
                {unreachable && <option value={mode}>{stepSource} (doesn't run before this step)</option>}
              </optgroup>
            )}
            {!referencesOnly && <option value="literal">A fixed value</option>}
            <option value="text">Edit as text</option>
          </select>
        </label>
        {(stepSource !== null || mode === 'item') &&
          (fields ? (
            <label>
              Field{' '}
              <select value={path} onChange={(event) => setPath(event.target.value)}>
                {!fields.some((field) => field.path.join('.') === path) && <option value={path}>{path || '(the whole output)'}</option>}
                {fields.map((field) => {
                  const differs = expectsType && field.type !== 'any' && expectsType !== 'any' && field.type !== expectsType
                  return (
                    <option key={field.path.join('.')} value={field.path.join('.')}>
                      {field.path.length ? field.path.join('.') : mode === 'item' ? '(the whole item)' : '(the whole output)'} · {field.type}
                      {differs ? ` (expects ${expectsType})` : ''}
                    </option>
                  )
                })}
              </select>
            </label>
          ) : (
            <PathText label="Path (optional)" value={path} onChange={setPath} />
          ))}
        {mode === 'literal' && <LiteralEditor value={value} expects={expects} onChange={onChange} id={`${baseId}-literal`} />}
        {mode === 'text' && <RawText value={value} onChange={onChange} />}
      </div>
      {value !== undefined && (
        <p className="small source-result">
          <span className="muted">Writes</span> <code>{JSON.stringify(value)}</code>
        </p>
      )}
      <Messages problems={problems} notes={notes} />
    </fieldset>
  )
}

function PathText({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  const [draft, setDraft] = useDraft(value)
  return (
    <label>
      {label}{' '}
      <input value={draft} spellCheck={false} onChange={(event) => setDraft(event.target.value)} onBlur={() => draft !== value && onChange(draft.trim())} />
    </label>
  )
}

function LiteralEditor({ id, value, expects, onChange }: { id: string; value: unknown; expects: JsonSchema | null; onChange: (value: unknown) => void }) {
  const type = expects ? typeText(expects) : typeof value === 'string' ? 'string' : 'any'
  const text = typeof value === 'string' && (type === 'string' || type === 'any') ? unescapeLiteral(value) : JSON.stringify(value)
  const [draft, setDraft] = useDraft(text)
  const [error, setError] = useState<string | null>(null)
  if (type === 'boolean') {
    return (
      <label>
        Value{' '}
        <select id={id} value={String(value === true)} onChange={(event) => onChange(event.target.value === 'true')}>
          <option value="true">true</option>
          <option value="false">false</option>
        </select>
      </label>
    )
  }
  const asString = type === 'string' || (type === 'any' && typeof value === 'string')
  const apply = () => {
    if (asString) {
      if (escapeLiteral(draft) !== value) onChange(escapeLiteral(draft))
      return
    }
    try {
      const parsed: unknown = JSON.parse(draft)
      setError(null)
      if (JSON.stringify(parsed) !== JSON.stringify(value)) onChange(parsed)
    } catch {
      setError(`Not valid JSON for ${type === 'any' ? 'a value' : `a ${type}`}.`)
    }
  }
  const multiline = type === 'array' || type === 'object'
  return (
    <label>
      Value{' '}
      {multiline ? (
        <textarea id={id} className="code-input" rows={3} value={draft} spellCheck={false} onChange={(event) => setDraft(event.target.value)} onBlur={apply} />
      ) : (
        <input id={id} type={type === 'integer' || type === 'number' ? 'number' : 'text'} value={draft} onChange={(event) => setDraft(event.target.value)} onBlur={apply}
          onKeyDown={(event) => event.key === 'Enter' && apply()} />
      )}
      {error && <span className="field-error">{error}</span>}
    </label>
  )
}

/** The value exactly as stored: a reference the picker can't express, or any literal. Not JSON reads as text. */
function RawText({ value, onChange }: { value: unknown; onChange: (value: unknown) => void }) {
  const text = typeof value === 'string' ? value : value === undefined ? '' : JSON.stringify(value)
  const [draft, setDraft] = useDraft(text)
  const apply = () => {
    if (draft === text) return
    if (draft === '') return onChange(undefined)
    if (draft.startsWith('$')) return onChange(draft)
    try {
      onChange(JSON.parse(draft))
    } catch {
      onChange(draft)
    }
  }
  return (
    <label>
      As text{' '}
      <input value={draft} spellCheck={false} onChange={(event) => setDraft(event.target.value)} onBlur={apply}
        onKeyDown={(event) => event.key === 'Enter' && apply()} />
    </label>
  )
}

/** "Always runs" or "Only when" a referenced value is (or is none of) some values; the source's enum is offered. */
function WhenField({ step, document, sources, catalog, problems, notes, onChange }: {
  step: StepDoc
  document: WorkflowDoc
  sources: Sources
  catalog: Catalog
  problems: StepProblem[]
  notes: WiringNote[]
  onChange: (when: ConditionDoc | undefined, message: string) => void
}) {
  const inputId = useId()
  const when = step.when
  const negated = when !== undefined && when.in === undefined
  const values = (negated ? when?.not_in : when?.in) ?? []
  const reference = when ? parseReference(when.value) : null
  const sourceSchema = reference?.root === 'steps' && reference.stepId ? catalog.outputOf(reference.stepId) : null
  const field = sourceSchema ? fieldsOf(sourceSchema, 4).find((candidate) => candidate.path.join('.') === reference!.path.join('.')) : undefined
  const choices = field?.enum
  const write = (next: { value?: string; negated?: boolean; values?: unknown[] }) => {
    const value = next.value ?? when?.value ?? ''
    const list = next.values ?? values
    const isNegated = next.negated ?? negated
    onChange(isNegated ? { value, not_in: list } : { value, in: list }, `Changed when ${step.id} runs.`)
  }
  return (
    <>
      <h3>When</h3>
      <div className="field">
        <label htmlFor={inputId}>Runs</label>
        <select
          id={inputId}
          value={when ? 'when' : 'always'}
          onChange={(event) =>
            event.target.value === 'always'
              ? onChange(undefined, `${step.id} always runs.`)
              : onChange({ value: '', in: [true] }, `${step.id} now runs only when a condition holds.`)
          }
        >
          <option value="always">Always</option>
          <option value="when">Only when…</option>
        </select>
      </div>
      {when && (
        <>
          <SourcePicker
            legend="value"
            hint="The value to test: an input, the item or an earlier step's output."
            value={when.value === '' ? undefined : when.value}
            expects={null}
            referencesOnly
            document={document}
            sources={sources}
            catalog={catalog}
            problems={problems.filter((p) => p.rest === 'when' || p.rest.startsWith('when.value'))}
            notes={notes}
            onChange={(value) => write({ value: typeof value === 'string' ? value : '' })}
          />
          <div className="field">
            <label htmlFor={`${inputId}-op`}>Test</label>
            <select id={`${inputId}-op`} value={negated ? 'not_in' : 'in'} onChange={(event) => write({ negated: event.target.value === 'not_in' })}>
              <option value="in">is one of</option>
              <option value="not_in">is none of</option>
            </select>
          </div>
          {choices ? (
            <fieldset className="source-row">
              <legend>Values</legend>
              {choices.map((choice) => (
                <label key={String(choice)} className="inline-label">
                  <input
                    type="checkbox"
                    checked={values.includes(choice)}
                    onChange={(event) => write({ values: event.target.checked ? [...values, choice] : values.filter((v) => v !== choice) })}
                  />{' '}
                  {String(choice)}
                </label>
              ))}
            </fieldset>
          ) : (
            <ValuesText values={values} type={typeof field?.type === 'string' ? field.type : undefined} onChange={(list) => write({ values: list })} />
          )}
          <Messages problems={problems.filter((p) => p.rest.startsWith('when.in') || p.rest.startsWith('when.not_in'))} />
        </>
      )}
    </>
  )
}

/**
 * A condition's values as comma-separated text. Shown as written in a condition, so a string that reads as another type
 * keeps its quotes ("true", "5") and editing never re-types it. Typed by the tested field when its type is known;
 * otherwise true, false and numbers are read as such and a quoted part stays text.
 */
function ValuesText({ values, type, onChange }: { values: unknown[]; type: string | undefined; onChange: (values: unknown[]) => void }) {
  const inputId = useId()
  const text = values.map(literalText).join(', ')
  const [draft, setDraft] = useDraft(text)
  const [error, setError] = useState<string | null>(null)
  const apply = () => {
    if (draft === text) return setError(null)
    const parts = draft.split(',').map((part) => part.trim()).filter(Boolean)
    const list: unknown[] = []
    for (const part of parts) {
      const value = typedValue(part, type)
      if (value instanceof Error) return setError(value.message)
      list.push(value)
    }
    setError(null)
    onChange(list)
  }
  const hint =
    type === 'string'
      ? 'Read as text.'
      : type === 'integer' || type === 'number'
        ? 'Read as numbers.'
        : type === 'boolean'
          ? 'true or false.'
          : 'true, false and numbers are read as such; quote one to keep it text: "5".'
  return (
    <div className="field">
      <label htmlFor={inputId}>Values (comma-separated)</label>
      <input id={inputId} value={draft} aria-invalid={error ? true : undefined} onChange={(event) => setDraft(event.target.value)} onBlur={apply}
        onKeyDown={(event) => event.key === 'Enter' && apply()} />
      <p className="muted small">{hint} A value containing a comma: edit it in the JSON view.</p>
      {error && <p className="field-error" role="alert">{error}</p>}
      <p className="small source-result">
        <span className="muted">Writes</span> <code>{JSON.stringify(values)}</code>
      </p>
    </div>
  )
}

/** One part of a condition's values, typed by the tested field's type when known: an Error says why it can't be. */
function typedValue(part: string, type: string | undefined): unknown {
  const unquoted = /^"(.*)"$/s.exec(part)?.[1]
  if (type === 'string') return unquoted ?? part
  if (type === 'integer' || type === 'number') {
    const number = Number(unquoted ?? part)
    if (!Number.isFinite(number) || (unquoted ?? part) === '') return new Error(`Not a number: ${part}.`)
    return type === 'integer' && !Number.isInteger(number) ? new Error(`Not a whole number: ${part}.`) : number
  }
  if (type === 'boolean') {
    const word = unquoted ?? part
    return word === 'true' ? true : word === 'false' ? false : new Error(`Not true or false: ${part}.`)
  }
  if (unquoted !== undefined) return unquoted
  try {
    const parsed: unknown = JSON.parse(part)
    return typeof parsed === 'object' && parsed !== null ? part : parsed
  } catch {
    return part
  }
}

