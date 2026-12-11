import { lazy, Suspense, useEffect, useId, useMemo, useRef, useState, type ReactNode, type RefObject } from 'react'

import { describeError, getDefinition, listDefinitions, listTools, type DefinitionSummary, type ToolInfo } from '../api'
import {
  insertStep,
  loopReaders,
  movesFor,
  ownSlots,
  moveToSlot,
  placeOf,
  nudge,
  places,
  removeStep,
  renameInput,
  renameStep,
  setTriggerType,
  STEP_ID,
  uniqueId,
  wiringNotes,
  type Place,
} from './canvasEdit'
import {
  allSteps, DAY_NAMES, DAYS, parseReference, scheduleDays, scheduleTimes, triggerText, TIER_TEXT, WEEKDAYS, type Day, type SkillDoc, type StepDoc, type TriggerDoc, type WorkflowDoc, type WorkflowInputDoc,
} from './definitions'
import { ACCESS, ACCESS_ORDER } from './access'
import { TRIGGER_NODE } from './graph'
import { GraphBoundary } from './GraphBoundary'
import { sourceFields } from './schemaEdit'
import { forEachOutput, inlined, inputSchemaOf, resolve, schemaAt, type Catalog, type JsonSchema } from './schemaFields'
import type { SkillEdit, SkillProblem } from './skillEdit'
import { SkillPanel } from './SkillPanel'
import { StepInspector, type StepProblem } from './StepInspector'
import { useDraft } from './useDraft'

const WorkflowGraph = lazy(() => import('./WorkflowGraph'))

/** A problem from the API, keyed to a step id (null: the workflow's own fields) rather than an index path. */
export interface CanvasProblem {
  step: string | null
  rest: string
  message: string
}

/** What the column beside the canvas shows: the selected step (or the workflow's settings), what can be added, the
 * assistant, or the followed run. */
export type CanvasSide = 'details' | 'components' | 'assistant' | 'runs'

const SIDE_LABEL: Record<CanvasSide, string> = { details: 'Details', components: 'Components', assistant: 'Assistant', runs: 'Runs' }
const SIDES: CanvasSide[] = ['details', 'components', 'assistant', 'runs']

/** The skill form's state, which the editor holds: the canvas mounts afresh on a view switch. */
export interface SkillEditing {
  edit: SkillEdit
  shown: boolean
  problems: SkillProblem[]
  failure: string | null
  saving: boolean
  onChange: (update: (edit: SkillEdit) => SkillEdit) => void
  onSave: () => void
  onClose: () => void
  onShow: () => void
}

const INPUT_TYPES = ['string', 'integer', 'number', 'boolean', 'array', 'object']

/** The palette and the schemas the source picker reads. Loaded once; skill documents as the workflow uses them. */
function useCatalog(document: WorkflowDoc, version: number) {
  const [tools, setTools] = useState<Map<string, ToolInfo> | null>(null)
  const [skills, setSkills] = useState<DefinitionSummary[] | null>(null)
  const [skillDocs, setSkillDocs] = useState<Map<string, SkillDoc>>(new Map())
  const [error, setError] = useState<string | null>(null)
  const asked = useRef(new Set<string>())
  const [visits, setVisits] = useState(0)
  const visit = visits + version
  const looked = useRef(visit)
  const loaded = useRef(false)

  // A skill may have been saved here (`version`) or in another tab: look again then, and on coming back.
  useEffect(() => {
    const back = () => setVisits((n) => n + 1)
    window.addEventListener('focus', back)
    return () => window.removeEventListener('focus', back)
  }, [])

  useEffect(() => {
    let current = true
    Promise.all([listTools(), listDefinitions('skill')])
      .then(([toolList, skillList]) => {
        if (!current) return
        loaded.current = true
        setTools(new Map(toolList.map((tool) => [tool.name, tool])))
        setSkills(skillList)
        setError(null)
      })
      .catch((failure) => {
        if (!current || loaded.current) return // what was loaded before still serves
        setTools(new Map())
        setSkills([])
        setError(describeError(failure))
      })
    return () => {
      current = false
    }
  }, [visit])

  const wanted = [...new Set(allSteps(document).map((step) => step.skill))]
    .filter((slug): slug is string => typeof slug === 'string' && slug !== '')
    .sort()
    .join(' ')
  useEffect(() => {
    if (looked.current !== visit) {
      looked.current = visit
      asked.current.clear()
    }
    for (const slug of wanted.split(' ').filter((candidate) => candidate && !asked.current.has(candidate))) {
      asked.current.add(slug)
      getDefinition('skill', slug)
        .then((found) => setSkillDocs((docs) => new Map(docs).set(slug, found.document as SkillDoc)))
        .catch(() => {}) // an unknown skill: its inputs are shown as written, and Save says what is wrong
    }
  }, [wanted, visit])

  return { tools, skills, skillDocs, error }
}

/** What each step outputs and what each loop's item is, as far as the tool and skill schemas say. */
function schemaReader(document: WorkflowDoc, tools: Map<string, ToolInfo>, skillDocs: Map<string, SkillDoc>) {
  const steps = new Map(allSteps(document).map((step) => [step.id, step]))
  const outputOf = (id: string, depth = 0): JsonSchema | null => {
    const step = steps.get(id)
    if (!step || depth > 4) return null
    if (step.type === 'tool') return (step.tool && (tools.get(step.tool)?.output_schema as JsonSchema)) || null
    if (step.type === 'skill' || step.type === 'agent') return (step.skill && (skillDocs.get(step.skill)?.output_schema as JsonSchema)) || null
    if (step.type === 'for_each') {
      const whole = (schema: JsonSchema | null) => (schema ? inlined(schema, schema) : {})
      const subs = step.steps ?? []
      return forEachOutput(
        whole(itemOf(id, depth + 1)),
        Object.fromEntries(subs.map((sub) => [sub.id, whole(outputOf(sub.id, depth + 1))])),
        subs.some((sub) => sub.type === 'agent'),
      )
    }
    return null
  }
  const itemOf = (id: string, depth = 0): JsonSchema | null => {
    const loop = steps.get(id)
    const reference = loop?.type === 'for_each' ? parseReference(loop.items) : null
    if (!reference || reference.root !== 'steps' || !reference.stepId) return null
    const root = outputOf(reference.stepId, depth + 1)
    const list = root ? schemaAt(root, reference.path) : null
    if (!root || !list?.items) return null
    return { ...resolve(list.items, root), $defs: root.$defs }
  }
  return { outputOf: (id: string) => outputOf(id), itemOf: (id: string) => itemOf(id) }
}

export function WorkflowCanvas({
  document,
  isNew,
  problems,
  selected,
  onSelect,
  onChange,
  onNotice,
  onEditJson,
  headingRef,
  focusRequest,
  side,
  onSide,
  assistant,
  assistantNote,
  runs,
  runNote,
  runMarks,
  preview,
  onEndPreview,
  catalogVersion,
  skill,
  onNewSkill,
  onEditSkill,
}: {
  document: WorkflowDoc
  isNew: boolean
  problems: CanvasProblem[]
  selected: string | null
  onSelect: (id: string | null) => void
  // `renamed`: a step's id changed, so whatever is keyed to the old id (its problems) follows it.
  onChange: (next: WorkflowDoc, message: string, select?: string | null, renamed?: { from: string; to: string }) => void
  onNotice: (message: string) => void // something refused: says why and changes nothing
  onEditJson: () => void
  headingRef: RefObject<HTMLHeadingElement | null>
  focusRequest: number // raised when a step is chosen: the inspector heading takes focus, once it is there
  side: CanvasSide
  onSide: (side: CanvasSide) => void
  assistant: ReactNode // the assistant's panel
  assistantNote: string | null // what it is doing while its panel is hidden
  runs: ReactNode // the followed run and the selected step's part in it
  runNote: string | null // how that run stands, while its panel is hidden
  runMarks: { marks: Record<string, string>; tones: Record<string, string> } | null // each step's status in that run
  preview: { document: WorkflowDoc; marks: Record<string, string> } | null // a proposed change, drawn instead and not editable
  onEndPreview: () => void
  catalogVersion: number // raised when a skill is saved here: the tools and skills are read again
  skill: SkillEditing | null // a skill being written or changed, in place of the details while it is shown
  onNewSkill: (place: Place, name: string) => void
  onEditSkill: (slug: string, step: string) => void
}) {
  const { tools, skills, skillDocs, error } = useCatalog(document, catalogVersion)
  const [adding, setAdding] = useState<Place | null>(null)
  const filterRef = useRef<HTMLInputElement>(null)
  const column = useRef<HTMLDivElement>(null)
  const returnTo = useRef<string | null>(null) // the slot whose chooser was cancelled: focus goes back to it
  const catalog: Catalog | null = useMemo(
    () =>
      tools && skills
        ? { tools, skills, skillDoc: (slug: string) => skillDocs.get(slug), ...schemaReader(document, tools, skillDocs) }
        : null,
    [document, tools, skills, skillDocs],
  )
  const exists = selected !== null && allSteps(document).some((step) => step.id === selected)

  // Focus follows the work: the chooser's filter when a slot opens it, the inspector heading when a step is chosen.
  useEffect(() => {
    if (adding) filterRef.current?.focus()
    else if (returnTo.current) {
      globalThis.document.querySelector<HTMLElement>(`[data-slot="${CSS.escape(returnTo.current)}"]`)?.focus()
      returnTo.current = null
    }
  }, [adding])
  const cancelAdding = () => {
    if (adding) returnTo.current = `${adding.parent ?? ''}:${adding.index}`
    setAdding(null)
  }
  const ready = catalog !== null
  const triggerHeading = useRef<HTMLHeadingElement>(null)
  // Read when focus is asked for, not a reason to move it: unselecting the trigger leaves focus where it is.
  const onTrigger = useRef(false)
  useEffect(() => {
    onTrigger.current = selected === TRIGGER_NODE
  })
  useEffect(() => {
    if (focusRequest > 0 && ready) (onTrigger.current ? triggerHeading : headingRef).current?.focus()
  }, [focusRequest, ready, headingRef])

  const stepProblems: Record<string, number> = {}
  for (const problem of problems) if (problem.step) stepProblems[problem.step] = (stepProblems[problem.step] ?? 0) + 1

  function attempt(make: () => WorkflowDoc, message: string, select?: string | null) {
    let next: WorkflowDoc
    try {
      next = make()
    } catch (refused) {
      onNotice(refused instanceof Error ? `Not moved: ${refused.message}` : 'Not moved.')
      return
    }
    onChange(next, message, select)
  }
  const moveTo = (id: string, slot: Place) => {
    const label = places(document).find((candidate) => candidate.place.parent === slot.parent && candidate.place.index === slot.index)?.label
    attempt(() => moveToSlot(document, id, slot), `Moved ${id} ${label ?? ''}.`.replace(' .', '.'))
  }

  const notesFor = (id: string) => {
    const step = allSteps(document).find((candidate) => candidate.id === id)
    const schema = step && catalog ? inputSchemaOf(step, catalog) : null
    return wiringNotes(document, id, schema ? (resolve(schema, schema).required ?? []) : [])
  }

  // What the skill being written could take: whatever is in scope where its step is, or will be.
  const skillPlace = skill?.edit.target ? ('place' in skill.edit.target ? skill.edit.target.place : placeOf(document, skill.edit.target.step)) : null
  const skillSources = () => {
    if (!catalog || !skillPlace) return []
    try {
      return sourceFields(document, skillPlace, catalog)
    } catch {
      return [] // its loop is gone: the skill can still be saved
    }
  }

  // Where Components adds: the + chosen on the canvas, else after the selected step (a loop: after the loop; the
  // trigger: first), else at the end.
  const selectedPlace = exists ? placeOf(document, selected) : null
  // A chosen + counts only while Components shows it and the document still has it (an undo or a delete may not).
  const slot = side === 'components' && adding && places(document).some((found) => found.place.parent === adding.parent && found.place.index === adding.index)
    ? adding
    : null
  const target: Place =
    slot ??
    (selected === TRIGGER_NODE
      ? { parent: null, index: 0 }
      : selectedPlace
        ? { parent: selectedPlace.parent, index: selectedPlace.index + 1 }
        : { parent: null, index: (document.steps ?? []).filter((step) => step && typeof step.id === 'string').length })

  function add(step: StepDoc, place: Place) {
    setAdding(null)
    onSide('details')
    attempt(() => insertStep(document, step, place), `Added ${step.id}.`, step.id)
  }

  // What a skill or agent step runs, on its card: an agent says how many tools it may call.
  const skillLabel = (slug: string) => {
    const found = skills?.find((skill) => skill.slug === slug)
    const count = found?.allowed_tools?.length ?? 0
    return count ? `${slug} · may call ${count} tool${count === 1 ? '' : 's'}` : slug
  }
  const toolAccess = (name: string) => tools?.get(name)?.access

  return (
    <div className="canvas-layout">
      <div className="canvas-column" tabIndex={-1} ref={column}>
        {error && (
          <p className="banner banner-error" role="alert">
            Could not load the tools and skills: {error} The canvas still edits; inputs are shown as written.
          </p>
        )}
        {preview && (
          <div className="banner banner-info preview-bar" role="status">
            <strong>Showing the proposed change. Not applied.</strong>{' '}
            <button
              type="button"
              className="link-button"
              onClick={() => {
                onEndPreview()
                column.current?.focus() // this button goes with the preview
              }}
            >
              Back to mine
            </button>
          </div>
        )}
        <GraphBoundary resetKey={preview?.document ?? document} fallback="The canvas can't draw this document. Edit it in the JSON view; Save lists what to fix.">
          <Suspense fallback={<p className="muted">Loading canvas…</p>}>
            {preview ? (
              <WorkflowGraph document={preview.document} selected={null} onSelect={() => {}} skillLabel={skillLabel} toolAccess={toolAccess} marks={preview.marks} />
            ) : (
            <WorkflowGraph
              document={document}
              selected={exists || selected === TRIGGER_NODE ? selected : null}
              onSelect={(id) => {
                setAdding(null)
                onSelect(id)
              }}
              problems={stepProblems}
              skillLabel={skillLabel}
              toolAccess={toolAccess}
              marks={runMarks?.marks}
              markTones={runMarks?.tones}
              editing={{
                adding: slot,
                onAdd: (place) => {
                  onSide('components')
                  setAdding(place)
                },
                onMove: moveTo,
                onNudge: (id, direction) => {
                  const slot = nudge(document, id, direction)
                  if (slot) moveTo(id, slot)
                },
                movesFor: (id) => movesFor(document, id).map((slot) => slot.place),
                ownSlots: (id) => ownSlots(document, id),
              }}
            />
            )}
          </Suspense>
        </GraphBoundary>
      </div>
      <div className="canvas-side">
        <div className="side-switch" role="group" aria-label="Beside the canvas">
          {SIDES.map((choice) => {
            const note = choice === 'assistant' ? assistantNote : choice === 'runs' ? runNote : null
            return (
              <button key={choice} type="button" className="secondary" aria-pressed={side === choice} onClick={() => onSide(choice)}>
                {SIDE_LABEL[choice]}
                {side !== choice && note ? ` · ${note}` : ''}
              </button>
            )
          })}
        </div>
        {side === 'details' && skill && !skill.shown && (
          <p className="banner banner-info">
            Unsaved skill {skill.edit.document.slug ? <code>{skill.edit.document.slug}</code> : 'without a name'}.{' '}
            <button type="button" className="link-button" onClick={skill.onShow}>
              Continue editing it
            </button>
          </p>
        )}
        {side === 'assistant' ? (
          assistant
        ) : side === 'runs' ? (
          runs
        ) : side === 'components' ? (
          !catalog ? (
            <p className="muted">Loading tools and skills…</p>
          ) : (
            <Components
              document={document}
              place={target}
              fromSlot={slot !== null}
              catalog={catalog}
              filterRef={filterRef}
              onChoose={add}
              onNewSkill={(name, place) => {
                setAdding(null)
                onSide('details')
                onNewSkill(place, name)
              }}
              onUseSelected={() => {
                setAdding(null)
                filterRef.current?.focus() // the link goes with the +
              }}
              onCancel={cancelAdding}
            />
          )
        ) : skill?.shown ? (
          <SkillPanel
            edit={skill.edit}
            workflow={document.slug}
            sources={skillSources()}
            tools={tools && tools.size > 0 ? [...tools.values()] : null}
            problems={skill.problems}
            failure={skill.failure}
            saving={skill.saving}
            onChange={skill.onChange}
            onSave={skill.onSave}
            onClose={skill.onClose}
          />
        ) : !catalog ? (
          <p className="muted">Loading tools and skills…</p>
        ) : exists ? (
          <GraphBoundary resetKey={document} fallback="This step can't be shown here. Edit it in the JSON view.">
            <StepInspector
              key={selected}
              document={document}
              id={selected}
              catalog={catalog}
              problems={problems.filter((problem) => problem.step === selected).map(({ rest, message }): StepProblem => ({ rest, message }))}
              notes={notesFor(selected)}
              headingRef={headingRef}
              onChangeStep={(step, message) => {
                const next = structuredClone(document)
                const found = allSteps(next).find((candidate) => candidate.id === selected)!
                for (const field of Object.keys(found) as (keyof StepDoc)[]) delete found[field]
                Object.assign(found, step)
                onChange(next, message)
              }}
              onRename={(to) => {
                const count = allSteps(document).reduce(
                  (total, step) =>
                    total +
                    [...Object.values(step.input ?? {}), step.when?.value, step.type === 'for_each' ? step.items : undefined].filter(
                      (value) => parseReference(value)?.stepId === selected,
                    ).length,
                  0,
                )
                const loop = loopReaders(document, selected)
                const byName = loop?.readers.length
                  ? ` ${loop.readers.join(', ')} read${loop.readers.length === 1 ? 's' : ''} ${loop.loop}'s output, where each item's outputs are named by step id: check ${loop.readers.length === 1 ? 'it doesn\'t' : 'they don\'t'} expect ${selected}.`
                  : ''
                onChange(
                  renameStep(document, selected, to),
                  `Renamed ${selected} to ${to}; ${count} reference${count === 1 ? '' : 's'} updated.${byName}`,
                  to,
                  { from: selected, to },
                )
              }}
              onMove={(slot) => moveTo(selected, slot)}
              onDelete={() => {
                const { document: next, dangling } = removeStep(document, selected)
                onChange(next, `Deleted ${selected}.${dangling.length ? ` ${dangling.join(', ')} still read${dangling.length === 1 ? 's' : ''} it.` : ''}`, null)
              }}
              onSelect={onSelect}
              onEditJson={onEditJson}
              onEditSkill={(slug) => onEditSkill(slug, selected)}
            />
          </GraphBoundary>
        ) : (
          <WorkflowSettings
            document={document}
            isNew={isNew}
            problems={problems.filter((problem) => problem.step === null)}
            headingRef={headingRef}
            triggerRef={triggerHeading}
            onChange={onChange}
          />
        )}
      </div>
    </div>
  )
}

type Entry = { key: string; name: string; text: string; meta?: string; step: () => StepDoc }

/**
 * Everything a step can run, by kind, with a filter: tools by what they touch, agents, skills, the approval and the
 * loop. Choosing one adds it at `place` (a + on the canvas, else after the selected step, else at the end), unwired,
 * and selects it.
 */
function Components({
  document,
  place,
  fromSlot,
  catalog,
  filterRef,
  onChoose,
  onNewSkill,
  onUseSelected,
  onCancel,
}: {
  document: WorkflowDoc
  place: Place
  fromSlot: boolean // the place is a + chosen on the canvas
  catalog: Catalog
  filterRef: RefObject<HTMLInputElement | null>
  onChoose: (step: StepDoc, place: Place) => void
  onNewSkill: (name: string, place: Place) => void // the filter's text, which nothing may have matched
  onUseSelected: () => void // forget the +: add after the selected step again
  onCancel: () => void // Escape: forget the + and go back to it
}) {
  const [filter, setFilter] = useState('')
  const filterId = useId()
  const wanted = filter.trim().toLowerCase()
  const label = places(document).find((slot) => slot.place.parent === place.parent && slot.place.index === place.index)?.label ?? 'at the end'
  const matches = (...texts: (string | null | undefined)[]) => texts.some((text) => text?.toLowerCase().includes(wanted))
  const required = (schema: JsonSchema | undefined) => (schema ? (resolve(schema, schema).required ?? []) : [])
  const toolEntry = (tool: ToolInfo, text?: string): Entry => {
    const takes = required(tool.input_schema as JsonSchema)
    return {
      key: `tool:${tool.name}`,
      name: tool.name,
      text: text ?? `${tool.description}${takes.length ? ` Takes ${takes.join(', ')}.` : ''}`,
      meta: tool.kind === 'data_query' ? 'Saved data query' : tool.kind === 'hunting_query' ? 'Saved hunting query' : undefined,
      step: () => ({ id: uniqueId(document, tool.name), type: 'tool', tool: tool.name, input: {} }),
    }
  }
  const allTools = [...catalog.tools.values()].sort((a, b) => a.name.localeCompare(b.name))
  const tools = allTools.filter((tool) => !tool.assistant && tool.access !== 'asks_person' && matches(tool.name, tool.description))
  const known = (tool: ToolInfo) => (tool.access && ACCESS_ORDER.includes(tool.access) ? tool.access : null)
  const toolGroups = [...ACCESS_ORDER.filter((access) => access !== 'asks_person'), null].map((access) => ({
    title: access ? ACCESS[access].label : 'Other tools',
    entries: tools.filter((tool) => known(tool) === access).map((tool) => toolEntry(tool)),
  }))
  const tier = (skill: DefinitionSummary) => (skill.model_tier ? TIER_TEXT[skill.model_tier] : '')
  const groups: { title: string; entries: Entry[] }[] = [
    {
      title: 'Agents',
      entries: catalog.skills
        .filter((skill) => skill.allowed_tools?.length && matches(skill.slug, skill.description))
        .map((skill) => ({
          key: `agent:${skill.slug}`,
          name: skill.slug,
          text: skill.description,
          meta: `${tier(skill)} · may call ${skill.allowed_tools!.length} tool${skill.allowed_tools!.length === 1 ? '' : 's'}`,
          step: () => ({ id: uniqueId(document, skill.slug), type: 'agent', skill: skill.slug, input: {} }),
        })),
    },
    {
      title: 'Skills',
      entries: catalog.skills
        .filter((skill) => !skill.allowed_tools?.length && matches(skill.slug, skill.description))
        .map((skill) => ({
          key: `skill:${skill.slug}`,
          name: skill.slug,
          text: skill.description,
          meta: tier(skill) || undefined,
          step: () => ({ id: uniqueId(document, skill.slug), type: 'skill', skill: skill.slug, input: {} }),
        })),
    },
    {
      title: 'Approval',
      entries: allTools
        .filter((tool) => tool.access === 'asks_person' && matches(tool.name, tool.description, 'approval', 'decision'))
        .map((tool) => toolEntry(tool, ACCESS.asks_person.sentence)),
    },
  ]
  if (place.parent === null && matches('loop', 'for each', 'for_each')) {
    groups.push({
      title: 'Loop',
      entries: [{
        key: 'for_each',
        name: 'for_each',
        text: 'Runs sub-steps once per item of a list, one item at a time.',
        step: () => ({ id: uniqueId(document, 'each'), type: 'for_each', items: '', max_items: 50, steps: [] }),
      }],
    })
  }
  const assistantTools = allTools.filter((tool) => tool.assistant)
  const assistantMatches = assistantTools.filter((tool) => matches(tool.name, tool.description))
  const nothing = tools.length === 0 && groups.every((group) => group.entries.length === 0) && assistantMatches.length === 0
  const list = (entries: Entry[]) => (
    <ul className="add-step-list">
      {entries.map((entry) => (
        <li key={entry.key}>
          <button type="button" className="add-step-entry" onClick={() => onChoose(entry.step(), place)}>
            <code>{entry.name}</code>
            {entry.meta && <span className="small">{entry.meta}</span>}
            <span className="muted small">{entry.text}</span>
          </button>
        </li>
      ))}
    </ul>
  )
  return (
    <section
      className="panel canvas-inspector"
      aria-labelledby="components-heading"
      onKeyDown={(event) => {
        if (event.key === 'Escape' && fromSlot) onCancel()
      }}
    >
      <h2 id="components-heading" tabIndex={-1}>
        Components
      </h2>
      <p>
        Adds {label}.{' '}
        {fromSlot && (
          <button type="button" className="link-button" onClick={onUseSelected}>
            Use the selected step
          </button>
        )}
      </p>
      <p className="muted small">Choose a + on the canvas to add somewhere else.</p>
      <div className="field">
        <label htmlFor={filterId}>Filter</label>
        <input id={filterId} ref={filterRef} value={filter} onChange={(event) => setFilter(event.target.value)} />
      </div>
      <button type="button" className="add-step-entry" onClick={() => onNewSkill(filter.trim(), place)}>
        <strong>New skill{filter.trim() && ` “${filter.trim()}”`}…</strong>
        <span className="muted small">One model call you describe here. Give it tools to make it an agent.</span>
      </button>
      {tools.length > 0 && (
        <>
          <h3>Tools</h3>
          {toolGroups.map((group) =>
            group.entries.length === 0 ? null : (
              <div key={group.title} role="group" aria-label={group.title}>
                <h4>{group.title}</h4>
                {list(group.entries)}
              </div>
            ),
          )}
        </>
      )}
      {groups.map((group) =>
        group.entries.length === 0 ? null : (
          <div key={group.title} role="group" aria-label={group.title}>
            <h3>{group.title}</h3>
            {list(group.entries)}
          </div>
        ),
      )}
      {assistantTools.length > 0 && (assistantMatches.length > 0 || !wanted) && (
        // Opened by a filter that matches one of them; closed otherwise, as they are rarely a workflow's.
        <details key={wanted ? 'filtered' : 'all'} open={wanted !== '' && assistantMatches.length > 0}>
          <summary>The library assistant's tools ({assistantTools.length})</summary>
          <p className="muted small">Tools the library assistant uses to read the library and write drafts.</p>
          {list((wanted ? assistantMatches : assistantTools).map((tool) => toolEntry(tool)))}
        </details>
      )}
      {nothing && <p className="muted">Nothing matches “{filter}”.</p>}
    </section>
  )
}

/** With no step selected: the workflow's name, description, budget, trigger and run inputs. */
function WorkflowSettings({
  document,
  isNew,
  problems,
  headingRef,
  triggerRef,
  onChange,
}: {
  document: WorkflowDoc
  isNew: boolean
  problems: CanvasProblem[]
  headingRef: RefObject<HTMLHeadingElement | null>
  triggerRef: RefObject<HTMLHeadingElement | null> // focused when the trigger's node is chosen
  onChange: (next: WorkflowDoc, message: string) => void
}) {
  const inputs: WorkflowInputDoc[] = Array.isArray(document.inputs) ? document.inputs : []
  const about = (prefix: string) => problems.filter((problem) => problem.rest === prefix || problem.rest.startsWith(`${prefix}.`))
  const set = (patch: Partial<WorkflowDoc>, message: string) => onChange({ ...document, ...patch }, message)
  const setInputs = (next: WorkflowInputDoc[], message: string) => set({ inputs: next }, message)
  return (
    <section className="panel canvas-inspector" aria-labelledby="inspector-heading">
      <h2 id="inspector-heading" tabIndex={-1} ref={headingRef}>
        Workflow settings
      </h2>
      <p className="muted small">Select a step to edit it. Components adds one.</p>
      {isNew && (
        <TextField label="Slug" value={document.slug ?? ''} hint="a-z, 0-9 and -; it names the workflow for good." problems={about('slug')}
          onChange={(slug) => set({ slug }, `Slug set to ${slug}.`)} />
      )}
      <TextField label="Name" value={document.name ?? ''} problems={about('name')} onChange={(name) => set({ name }, 'Renamed the workflow.')} />
      <TextField label="Description" value={document.description ?? ''} multiline problems={about('description')}
        onChange={(description) => set({ description }, 'Changed the description.')} />
      <TextField
        label="Token budget"
        value={String(document.limits?.token_budget ?? '')}
        type="number"
        hint="The most tokens one run may spend; the platform caps it."
        validate={(text) => (/^[1-9][0-9]*$/.test(text.trim()) ? null : 'A whole number of tokens, at least 1.')}
        problems={about('limits')}
        onChange={(text) => set({ limits: { ...(document.limits ?? {}), token_budget: Number(text.trim()) } }, `Token budget set to ${text.trim()}.`)}
      />
      <TriggerSettings document={document} problems={about('trigger')} headingRef={triggerRef} onChange={onChange} />
      <h3>Run inputs</h3>
      {about('inputs').length > 0 && <ProblemList problems={about('inputs')} />}
      {inputs.map((input, index) => (
        <fieldset key={index} className="source-row">
          <legend>
            <code>{input.name}</code>
          </legend>
          <div className="source-controls">
            <TextField
              label="Name"
              value={input.name}
              validate={(name) =>
                !STEP_ID.test(name)
                  ? 'Use a-z, 0-9 and _, starting with a letter.'
                  : inputs.some((other, at) => at !== index && other.name === name)
                    ? `'${name}' is already an input.`
                    : null
              }
              onChange={(name) => onChange(renameInput(document, input.name, name), `Renamed the input ${input.name} to ${name}; references updated.`)}
            />
            <label>
              Type{' '}
              <select
                value={input.type}
                onChange={(event) => setInputs(inputs.map((other, at) => (at === index ? { ...other, type: event.target.value } : other)), `${input.name} is now ${event.target.value}.`)}
              >
                {INPUT_TYPES.map((type) => (
                  <option key={type}>{type}</option>
                ))}
              </select>
            </label>
            <label className="inline-label">
              <input
                type="checkbox"
                checked={input.required !== false}
                onChange={(event) =>
                  setInputs(inputs.map((other, at) => (at === index ? { ...other, required: event.target.checked } : other)), `${input.name} is ${event.target.checked ? 'required' : 'optional'}.`)
                }
              />{' '}
              Required
            </label>
            <button type="button" className="link-button" onClick={() => setInputs(inputs.filter((_, at) => at !== index), `Removed the input ${input.name}.`)}>
              Remove {input.name}
            </button>
          </div>
          <TextField
            label="Description"
            value={input.description ?? ''}
            onChange={(description) => setInputs(inputs.map((other, at) => (at === index ? { ...other, description } : other)), `Described ${input.name}.`)}
          />
        </fieldset>
      ))}
      <button
        type="button"
        className="secondary"
        onClick={() => {
          const taken = new Set(inputs.map((input) => input.name))
          let name = 'input'
          for (let n = 2; taken.has(name); n++) name = `input_${n}`
          setInputs([...inputs, { name, type: 'string', description: '' }], `Added the input ${name}.`)
        }}
      >
        Add an input
      </button>
    </section>
  )
}

const TRIGGER_CHOICES: { type: TriggerDoc['type']; label: string }[] = [
  { type: 'manual', label: 'Only when someone runs it' },
  { type: 'new_article', label: 'For each new article that passes the priority gate' },
  { type: 'schedule', label: 'On a schedule' },
]

/** The trigger: who or what queues a run. Each choice writes the document's `trigger`; the API checks it on Check and Save. */
function TriggerSettings({ document, problems, headingRef, onChange }: {
  document: WorkflowDoc
  problems: CanvasProblem[]
  headingRef: RefObject<HTMLHeadingElement | null>
  onChange: (next: WorkflowDoc, message: string) => void
}) {
  const name = useId()
  const trigger: TriggerDoc = document.trigger ?? { type: 'manual' }
  const integers = (document.inputs ?? []).filter((input) => input.type === 'integer')
  const set = (next: TriggerDoc, message: string) => onChange({ ...document, trigger: next }, message)
  return (
    <fieldset className="source-row" aria-labelledby="workflow-trigger">
      <h3 id="workflow-trigger" className="fieldset-heading" tabIndex={-1} ref={headingRef}>
        Trigger
      </h3>
      <div className="trigger-options">
        {TRIGGER_CHOICES.map((choice) => (
          <label key={choice.type} className="inline-label">
            <input
              type="radio"
              name={name}
              checked={trigger.type === choice.type}
              onChange={() => {
                const next = setTriggerType(document, choice.type)
                onChange(next, `${triggerText(next.trigger)}${(next.inputs?.length ?? 0) > (document.inputs?.length ?? 0) ? ' Added the input article_id for it.' : ''}`)
              }}
            />
            {choice.label}
          </label>
        ))}
      </div>
      {trigger.type === 'new_article' && (
        <label className="inline-label">
          Article id goes to{' '}
          <select value={trigger.input} onChange={(event) => set({ ...trigger, input: event.target.value }, `The article id goes to ${event.target.value}.`)}>
            {!integers.some((input) => input.name === trigger.input) && <option value={trigger.input}>{trigger.input} (not an integer input)</option>}
            {integers.map((input) => (
              <option key={input.name}>{input.name}</option>
            ))}
          </select>
        </label>
      )}
      {trigger.type === 'schedule' && (
        <>
          <TextField
            label="Times (UTC)"
            value={scheduleTimes(trigger).join(', ')}
            hint="One or more times a day, 24-hour, separated by commas: 09:00, 17:00."
            validate={timesProblem}
            onChange={(text) => {
              const times = parseTimes(text)
              const next = { ...trigger, daily_at: times.length === 1 ? times[0] : times }
              set(next, triggerText(next))
            }}
          />
          <DaysField trigger={trigger} onChange={(next) => set(next, triggerText(next))} />
          <TextField
            label="Run input (JSON)"
            value={JSON.stringify(trigger.input ?? {})}
            multiline
            hint="The input every scheduled run gets, as a JSON object of run input values."
            validate={(text) => {
              try {
                const parsed: unknown = JSON.parse(text)
                return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? null : 'A JSON object, such as {"article_id": 12}.'
              } catch {
                return 'Not valid JSON; a JSON object, such as {"article_id": 12}.'
              }
            }}
            onChange={(text) => set({ ...trigger, input: JSON.parse(text) as Record<string, unknown> }, 'Changed the scheduled run input.')}
          />
        </>
      )}
      <p className="muted small">
        {trigger.type === 'manual'
          ? 'Runs from the library or an article page.'
          : trigger.type === 'schedule'
            ? 'Fires at the first worker pass at or after each time, on the days ticked. If the worker was down, only the latest time that has passed that day runs; missed days are not made up. With one time a day, a day it has already run, a new time waits until tomorrow. Only the latest saved version’s trigger is live, and the platform caps triggered runs a day: times past the cap don’t run.'
            : 'Each workflow gets a few triggered runs a day (the platform sets how many), and nothing runs without a worker. Only the latest saved version’s trigger is live.'}
      </p>
      {problems.length > 0 && <ProblemList problems={problems} />}
    </fieldset>
  )
}

const TIME = /^([01][0-9]|2[0-3]):[0-5][0-9]$/

function parseTimes(text: string): string[] {
  return [...new Set(text.split(/[\s,]+/).filter(Boolean))].sort()
}

function timesProblem(text: string): string | null {
  const times = text.split(/[\s,]+/).filter(Boolean)
  if (times.length === 0) return 'At least one time, as HH:MM.'
  const bad = times.find((time) => !TIME.test(time))
  if (bad) return `${bad} isn't a time as HH:MM, 24-hour, UTC.`
  if (new Set(times).size > 24) return 'At most 24 times a day.'
  return null
}

/** The days a schedule runs on: a box per day, with Every day and Weekdays as shortcuts. All seven means every day. */
function DaysField({ trigger, onChange }: {
  trigger: Extract<TriggerDoc, { type: 'schedule' }>
  onChange: (next: Extract<TriggerDoc, { type: 'schedule' }>) => void
}) {
  const chosen: Day[] = scheduleDays(trigger) ?? [...DAYS]
  const [lastDay, setLastDay] = useState(false)
  // Written in the stored order (type, daily_at, days, input), so an unchanged trigger reads as unchanged.
  const write = (days: Day[]) => {
    setLastDay(false)
    const { type, daily_at, input } = trigger
    onChange(days.length === DAYS.length ? { type, daily_at, input } : { type, daily_at, days: DAYS.filter((day) => days.includes(day)), input })
  }
  const toggle = (day: Day, on: boolean) => {
    if (on && chosen.length === 1) return setLastDay(true) // a schedule runs on at least one day
    write(on ? chosen.filter((other) => other !== day) : [...chosen, day])
  }
  return (
    <fieldset className="schedule-days">
      <legend>Days (UTC)</legend>
      <div className="trigger-options">
        {DAYS.map((day) => {
          const on = chosen.includes(day)
          return (
            <label key={day} className="inline-label">
              <input type="checkbox" checked={on} onChange={() => toggle(day, on)} />
              {DAY_NAMES[day]}
            </label>
          )
        })}
      </div>
      <div className="trigger-options">
        <button type="button" className="link-button small" onClick={() => write([...DAYS])}>
          Every day
        </button>
        <button type="button" className="link-button small" onClick={() => write(WEEKDAYS)}>
          Weekdays
        </button>
      </div>
      {lastDay && (
        <p className="field-error" role="alert">
          A schedule runs on at least one day. Tick another day first, or switch the trigger off.
        </p>
      )}
    </fieldset>
  )
}

function ProblemList({ problems }: { problems: CanvasProblem[] }) {
  return (
    <ul className="inspector-messages">
      {problems.map((problem, index) => (
        <li key={index} className="field-error">
          <strong>Problem:</strong> {problem.rest ? <code>{problem.rest}</code> : null} {problem.message}
        </li>
      ))}
    </ul>
  )
}

/** A text field that applies on blur or Enter, so typing doesn't make an undo step per key. */
function TextField({ label, value, hint, type = 'text', multiline = false, problems = [], validate, onChange }: {
  label: string
  value: string
  hint?: string
  type?: string
  multiline?: boolean
  problems?: CanvasProblem[]
  validate?: (value: string) => string | null // a reason not to apply it, shown under the field
  onChange: (value: string) => void
}) {
  const inputId = useId()
  const [draft, setDraft] = useDraft(value)
  const [error, setError] = useState<string | null>(null)
  const apply = () => {
    if (draft === value) return setError(null)
    const reason = validate?.(draft) ?? null
    setError(reason)
    if (!reason) onChange(draft)
  }
  return (
    <div className="field">
      <label htmlFor={inputId}>{label}</label>
      {multiline ? (
        <textarea id={inputId} rows={3} value={draft} onChange={(event) => setDraft(event.target.value)} onBlur={apply} />
      ) : (
        <input id={inputId} type={type} value={draft} aria-invalid={error ? true : undefined} onChange={(event) => setDraft(event.target.value)}
          onBlur={apply} onKeyDown={(event) => event.key === 'Enter' && apply()} />
      )}
      {hint && <p className="muted small">{hint}</p>}
      {error && <p className="field-error">{error}</p>}
      {problems.length > 0 && <ProblemList problems={problems} />}
    </div>
  )
}
