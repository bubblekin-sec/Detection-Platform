import { describe, expect, it } from 'vitest'

import type { SchemaDoc, WorkflowDoc } from './definitions'
import { addField, asSkillSchema, kindOf, removeField, renameField, sourceFields, uniqueField, withKind } from './schemaEdit'
import type { Catalog, JsonSchema } from './schemaFields'

describe('schema edits', () => {
  const schema: SchemaDoc = addField(addField({ type: 'object' }, 'title', { type: 'string', maxLength: 9 }), 'note', { type: 'string' }, false)

  it('adds, renames in place and removes fields, keeping what is required', () => {
    expect(schema).toEqual({
      type: 'object', properties: { title: { type: 'string', maxLength: 9 }, note: { type: 'string' } }, required: ['title'],
    })
    const renamed = renameField(schema, 'title', 'heading')
    expect(Object.keys(renamed.properties!)).toEqual(['heading', 'note'])
    expect(renamed.required).toEqual(['heading'])
    expect(renameField(schema, 'title', 'note')).toBe(schema) // taken
    expect(removeField(schema, 'title')).toEqual({ type: 'object', properties: { note: { type: 'string' } }, required: [] })
    expect(uniqueField(schema, 'note')).toBe('note_2')
    expect(uniqueField(schema, 'constructor')).toBe('constructor')
  })

  it('changes a type without carrying bounds that no longer apply, and knows what it cannot edit', () => {
    expect(withKind({ type: 'string', maxLength: 9, description: 'Why.' }, 'integer')).toEqual({ type: 'integer', description: 'Why.' })
    expect(withKind(schema.properties!.title, 'string')).toBe(schema.properties!.title)
    expect(kindOf({ type: 'string', enum: ['a'] })).toBe('enum')
    expect(kindOf({ type: 'null' })).toBeNull()
  })
})

describe('asSkillSchema', () => {
  it('lists every field of nested objects, with those that may be null left optional', () => {
    // As pydantic writes a tool's output: references, nullable unions and defaults.
    const output: JsonSchema = {
      type: 'object', required: ['items'],
      properties: {
        items: { type: 'array', items: { $ref: '#/$defs/Hit' } },
        total: { type: 'integer', default: 0 },
        note: { anyOf: [{ type: 'string' }, { type: 'null' }], default: null },
      },
      $defs: { Hit: { type: 'object', required: ['id', 'kind'], properties: { id: { type: 'string' }, kind: { type: 'string', enum: ['ip', 'url'] } } } },
    }

    expect(asSkillSchema(output, output)).toEqual({
      type: 'object',
      properties: {
        items: { type: 'array', items: { type: 'object', properties: { id: { type: 'string' }, kind: { type: 'string', enum: ['ip', 'url'] } }, required: ['id', 'kind'] } },
        total: { type: 'integer' },
        note: { type: 'string' },
      },
      required: ['items', 'total'],
    })
  })

  it('says nothing for what a skill cannot take: free-form objects, several shapes, anything too deep', () => {
    expect(asSkillSchema({ type: 'object' }, {})).toBeNull()
    expect(asSkillSchema({ type: 'object', properties: { any: {} } }, {})).toBeNull()
    expect(asSkillSchema({ anyOf: [{ type: 'string' }, { type: 'integer' }] }, {})).toBeNull()
    const node: JsonSchema = { type: 'object', properties: { next: { $ref: '#/$defs/Node' } } }
    expect(asSkillSchema(node, { $defs: { Node: node } })).toBeNull()
  })
})

describe('sourceFields', () => {
  const outputs: Record<string, JsonSchema> = {
    article: { type: 'object', required: ['title', 'raw'], properties: { title: { type: 'string' }, raw: { type: 'object' } } },
    extract: { type: 'object', required: ['iocs'], properties: { iocs: { type: 'array', items: { type: 'object', properties: { value: { type: 'string' } }, required: ['value'] } } } },
  }
  const catalog = {
    outputOf: (id: string) => outputs[id] ?? null,
    itemOf: () => ({ type: 'object', properties: { value: { type: 'string' } }, required: ['value'] }),
  } as unknown as Catalog
  const document: WorkflowDoc = {
    inputs: [{ name: 'days', type: 'integer' }, { name: 'extra', type: 'object' }],
    steps: [
      { id: 'article', type: 'tool', tool: 'x' },
      { id: 'extract', type: 'skill', skill: 'y', when: { value: '$input.days', in: [1] } },
      { id: 'each', type: 'for_each', items: '$steps.extract.output.iocs', steps: [{ id: 'look', type: 'tool', tool: 'z' }] },
    ],
  }

  it('offers what is in scope at a place, nearest first, each with the reference that wires it', () => {
    const found = sourceFields(document, { parent: null, index: 2 }, catalog)

    expect(found.map(({ reference, optional }) => [reference, optional])).toEqual([
      ['$steps.extract.output.iocs', true], // the step may be skipped
      ['$steps.article.output.title', false], // not `raw`: a skill can't take a free-form object
      ['$input.days', false],
    ])
    expect(sourceFields(document, { parent: null, index: 0 }, catalog).map(({ reference }) => reference)).toEqual(['$input.days'])
  })

  it('offers the item inside a loop', () => {
    expect(sourceFields(document, { parent: 'each', index: 0 }, catalog).slice(0, 2).map(({ reference, name }) => [reference, name])).toEqual([
      ['$item', 'item'], ['$item.value', 'value'],
    ])
  })
})
