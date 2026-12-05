import { describe, expect, it } from 'vitest'

import type { WorkflowDoc } from './definitions'
import {
  insertStep, moveStep, moveToSlot, movesFor, nudge, places, removeStep, renameInput, renameStep, setStepField, setTriggerType, sourcesBefore, uniqueId,
  wiringNotes,
} from './canvasEdit'
import { fieldsOf, schemaAt, type JsonSchema } from './schemaFields'

const doc = (): WorkflowDoc => ({
  slug: 'w',
  inputs: [{ name: 'article_id', type: 'integer' }],
  steps: [
    { id: 'article', type: 'tool', tool: 'get_article', input: { article_id: '$input.article_id' } },
    { id: 'understand', type: 'skill', skill: 'extract-behaviours', input: { article: '$steps.article.output' } },
    {
      id: 'assess', type: 'for_each', items: '$steps.understand.output.behaviours',
      steps: [
        { id: 'candidates', type: 'tool', tool: 'catalog_candidates', input: { text: '$item.summary' } },
        {
          id: 'judge', type: 'skill', skill: 'judge-coverage',
          input: { candidates: '$steps.candidates.output.candidates', article: '$steps.article.output.title' },
          when: { value: '$steps.candidates.output.count', not_in: [0] },
        },
      ],
    },
  ],
})

describe('canvas edits', () => {
  it('renames a step and every reference to it, including a deeper path, a when and items', () => {
    const renamed = renameStep(doc(), 'understand', 'behaviours')
    expect(renamed.steps![1].id).toBe('behaviours')
    expect(renamed.steps![2].items).toBe('$steps.behaviours.output.behaviours')

    const again = renameStep(doc(), 'candidates', 'found')
    const judge = again.steps![2].steps![1]
    expect(judge.input!.candidates).toBe('$steps.found.output.candidates')
    expect(judge.when!.value).toBe('$steps.found.output.count')
    expect(judge.input!.article).toBe('$steps.article.output.title') // others untouched
  })

  it('does not rewrite a literal that only looks like a reference prefix', () => {
    const document = doc()
    document.steps![1].input = { article: '$steps.articles.output', note: 'see $steps.article.output' }
    const renamed = renameStep(document, 'article', 'a')
    expect(renamed.steps![1].input).toEqual({ article: '$steps.articles.output', note: 'see $steps.article.output' })
  })

  it('inserts at a position, at the top level or inside a for_each, without changing the original', () => {
    const original = doc()
    const added = insertStep(original, { id: 'x', type: 'tool', tool: 't', input: {} }, { parent: null, index: 1 })
    expect(added.steps!.map((step) => step.id)).toEqual(['article', 'x', 'understand', 'assess'])
    expect(original.steps).toHaveLength(3)

    const inner = insertStep(original, { id: 'y', type: 'tool', tool: 't', input: {} }, { parent: 'assess', index: 2 })
    expect(inner.steps![2].steps!.map((step) => step.id)).toEqual(['candidates', 'judge', 'y'])
  })

  it('moves a step up, down, into and out of a for_each, but never a for_each into one', () => {
    expect(moveStep(doc(), 'understand', { parent: null, index: 0 }).steps!.map((s) => s.id)).toEqual(['understand', 'article', 'assess'])
    expect(moveStep(doc(), 'article', { parent: null, index: 1 }).steps!.map((s) => s.id)).toEqual(['understand', 'article', 'assess'])

    const out = moveStep(doc(), 'judge', { parent: null, index: 3 })
    expect(out.steps!.map((s) => s.id)).toEqual(['article', 'understand', 'assess', 'judge'])
    expect(out.steps![2].steps!.map((s) => s.id)).toEqual(['candidates'])

    const into = moveStep(doc(), 'understand', { parent: 'assess', index: 0 })
    expect(into.steps!.map((s) => s.id)).toEqual(['article', 'assess'])
    expect(into.steps![1].steps!.map((s) => s.id)).toEqual(['understand', 'candidates', 'judge'])

    expect(() => moveStep(doc(), 'assess', { parent: 'assess', index: 0 })).toThrow()
  })

  it('removes a step and reports the steps that still refer to it', () => {
    const { document, dangling } = removeStep(doc(), 'candidates')
    expect(document.steps![2].steps!.map((s) => s.id)).toEqual(['judge'])
    expect(dangling).toEqual(['judge'])
    expect(removeStep(doc(), 'assess').document.steps!.map((s) => s.id)).toEqual(['article', 'understand'])
  })

  it('sets a field on a step, deleting it when undefined', () => {
    const withWhen = setStepField(doc(), 'article', 'when', { value: '$input.article_id', in: [1] })
    expect(withWhen.steps![0].when).toEqual({ value: '$input.article_id', in: [1] })
    expect(setStepField(withWhen, 'article', 'when', undefined).steps![0]).not.toHaveProperty('when')
  })

  it('lists the sources a step may read: earlier steps, and the loop item inside a for_each', () => {
    expect(sourcesBefore(doc(), 'understand')).toEqual({ steps: ['article'], item: false })
    expect(sourcesBefore(doc(), 'judge')).toEqual({ steps: ['article', 'understand', 'candidates'], item: true })
    expect(sourcesBefore(doc(), 'assess')).toEqual({ steps: ['article', 'understand'], item: false })
  })

  it('makes an unused id from a name', () => {
    expect(uniqueId(doc(), 'get_article')).toBe('get_article')
    expect(uniqueId(doc(), 'article')).toBe('article_2')
    expect(uniqueId(doc(), 'Judge Coverage!')).toBe('judge_coverage')
  })

  it('lists every slot in order and the ones a step can move to', () => {
    expect(places(doc()).map((slot) => slot.label)).toEqual([
      'before article', 'after article', 'after understand',
      'inside assess, first', 'inside assess, after candidates', 'inside assess, after judge', 'after assess',
    ])
    expect(movesFor(doc(), 'assess').map((slot) => slot.label)).toEqual(['before article', 'after article'])
    expect(movesFor(doc(), 'candidates').map((slot) => slot.label)).toContain('after assess')
    expect(movesFor(doc(), 'candidates').map((slot) => slot.label)).not.toContain('inside assess, first')
  })

  it('moves to a slot counted before the move, and refuses to empty a for_each', () => {
    expect(moveToSlot(doc(), 'article', { parent: null, index: 2 }).steps!.map((s) => s.id)).toEqual(['understand', 'article', 'assess'])
    expect(moveToSlot(doc(), 'judge', { parent: 'assess', index: 0 }).steps![2].steps!.map((s) => s.id)).toEqual(['judge', 'candidates'])
    const lonely = moveToSlot(doc(), 'judge', { parent: null, index: 3 })
    expect(() => moveToSlot(lonely, 'candidates', { parent: null, index: 0 })).toThrow('assess needs at least one sub-step.')
    expect(movesFor(lonely, 'candidates')).toEqual([]) // nowhere else to offer, so Move up and Move down are off
    expect(nudge(lonely, 'candidates', -1)).toBeNull()
  })

  it('nudges a step one place at a time, into a loop and out again', () => {
    expect(nudge(doc(), 'article', -1)).toBeNull()
    expect(nudge(doc(), 'understand', 1)).toEqual({ parent: 'assess', index: 0 })
    expect(nudge(doc(), 'candidates', -1)).toEqual({ parent: null, index: 2 }) // out, above the loop
    expect(nudge(doc(), 'judge', 1)).toEqual({ parent: null, index: 3 }) // out, below the loop
    expect(nudge(doc(), 'assess', -1)).toEqual({ parent: null, index: 1 })
    expect(nudge(doc(), 'assess', 1)).toBeNull()
  })

  it('renames a run input everywhere it is read', () => {
    const renamed = renameInput(doc(), 'article_id', 'id')
    expect(renamed.inputs![0].name).toBe('id')
    expect(renamed.steps![0].input!.article_id).toBe('$input.id')
  })

  it('renames the input a trigger feeds, and the fixed value a schedule gives it', () => {
    expect(renameInput({ ...doc(), trigger: { type: 'new_article', input: 'article_id' } }, 'article_id', 'id').trigger)
      .toEqual({ type: 'new_article', input: 'id' })
    expect(renameInput({ ...doc(), trigger: { type: 'schedule', daily_at: '06:00', input: { article_id: 7 } } }, 'article_id', 'id').trigger)
      .toEqual({ type: 'schedule', daily_at: '06:00', input: { id: 7 } })
  })

  it('switches the trigger, feeding a new article to an integer input it adds when there is none', () => {
    expect(setTriggerType(doc(), 'new_article').trigger).toEqual({ type: 'new_article', input: 'article_id' })
    const without = setTriggerType({ ...doc(), inputs: [{ name: 'who', type: 'string' }] }, 'new_article')
    expect(without.trigger).toEqual({ type: 'new_article', input: 'article_id' })
    expect(without.inputs).toEqual([{ name: 'who', type: 'string' }, { name: 'article_id', type: 'integer', description: 'The new article.' }])
    expect(setTriggerType(doc(), 'schedule').trigger).toEqual({ type: 'schedule', daily_at: '06:00', input: {} })
    expect(setTriggerType({ ...doc(), trigger: { type: 'schedule', daily_at: '09:15', input: {} } }, 'manual').trigger).toEqual({ type: 'manual' })
  })

  it('notes wiring that cannot work where the step now is, and required inputs left unwired', () => {
    expect(wiringNotes(doc(), 'judge', ['candidates', 'behaviour'])).toEqual([{ field: 'input.behaviour', text: 'Not wired; it is required.' }])
    const moved = moveToSlot(doc(), 'judge', { parent: 'assess', index: 0 })
    expect(wiringNotes(moved, 'judge')).toEqual([
      { field: 'input.candidates', text: "Reads candidates, which doesn't run before it here." },
      { field: 'when', text: "Reads candidates, which doesn't run before it here." },
    ])
    const out = moveToSlot(doc(), 'candidates', { parent: null, index: 1 })
    expect(wiringNotes(out, 'candidates')).toEqual([{ field: 'input.text', text: 'Uses $item outside a for_each.' }])
    expect(wiringNotes(removeStep(doc(), 'article').document, 'understand')[0].text).toBe('Reads article, a step that no longer exists.')
  })
})

describe('schema fields', () => {
  const schema: JsonSchema = {
    type: 'object',
    properties: { verdict: { enum: ['covered', 'not_covered'], type: 'string' }, rules: { type: 'array', items: { $ref: '#/$defs/Rule' } }, hit: { anyOf: [{ $ref: '#/$defs/Rule' }, { type: 'null' }] } },
    $defs: { Rule: { type: 'object', properties: { id: { type: 'string' } } } },
  }

  it('lists an output and its fields two levels deep, following $ref and nullable anyOf', () => {
    expect(fieldsOf(schema).map((field) => [field.path.join('.'), field.type])).toEqual([
      ['', 'object'], ['verdict', 'string'], ['rules', 'array'], ['hit', 'object'], ['hit.id', 'string'],
    ])
    expect(fieldsOf(schema)[1].enum).toEqual(['covered', 'not_covered'])
    expect(schemaAt(schema, ['hit', 'id'])).toEqual({ type: 'string' })
    expect(schemaAt(schema, ['nope'])).toBeNull()
  })
})
