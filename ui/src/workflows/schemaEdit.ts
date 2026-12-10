/**
 * Edits to a skill's input or output schema, as the form makes them, and fields taken from what an earlier step outputs.
 * Pure: every edit returns a new schema, and whatever the form has no control for is kept. The subset is the engine's
 * (workflow_engine/schemas.py): closed objects, and a field left out of `required` may be null.
 */

import { sourcesBefore, insertStep, type Place } from './canvasEdit'
import type { SchemaDoc, WorkflowDoc } from './definitions'
import { resolve, typeText, type Catalog, type JsonSchema } from './schemaFields'

/** What the form offers as a field's type. */
export type FieldKind = 'string' | 'enum' | 'integer' | 'number' | 'boolean' | 'array' | 'object'
export const FIELD_KINDS: Record<FieldKind, string> = {
  string: 'Text', enum: 'One of…', integer: 'Whole number', number: 'Number', boolean: 'Yes or no', array: 'List', object: 'Object',
}
/** What a list may hold. A list of lists is edited as JSON. */
export const ITEM_KINDS: Partial<Record<FieldKind, string>> = {
  string: 'text', enum: 'one of…', integer: 'whole numbers', number: 'numbers', boolean: 'yes or no', object: 'objects',
}

/** Null when the form has no control for it (a list of lists, a type it doesn't know). */
export function kindOf(schema: SchemaDoc | undefined): FieldKind | null {
  if (!schema) return null
  if (schema.type === 'string') return schema.enum ? 'enum' : 'string'
  return schema.type !== undefined && schema.type in FIELD_KINDS ? (schema.type as FieldKind) : null
}

function blank(kind: FieldKind): SchemaDoc {
  if (kind === 'enum') return { type: 'string', enum: [] }
  if (kind === 'array') return { type: 'array', items: { type: 'string' } }
  if (kind === 'object') return { type: 'object', properties: {}, required: [] }
  return { type: kind }
}

/** A field as another type: its description stays, its bounds and fields don't. */
export function withKind(schema: SchemaDoc, kind: FieldKind): SchemaDoc {
  if (kindOf(schema) === kind) return schema
  return { ...blank(kind), ...(schema.description && { description: schema.description }) }
}

export function setField(schema: SchemaDoc, name: string, field: SchemaDoc): SchemaDoc {
  return { ...schema, properties: { ...schema.properties, [name]: field } }
}

export function setRequired(schema: SchemaDoc, name: string, required: boolean): SchemaDoc {
  const others = (schema.required ?? []).filter((other) => other !== name)
  return { ...schema, required: required ? [...others, name] : others }
}

export function addField(schema: SchemaDoc, name: string, field: SchemaDoc, required = true): SchemaDoc {
  return setRequired(setField({ type: 'object', ...schema }, name, field), name, required)
}

export function removeField(schema: SchemaDoc, name: string): SchemaDoc {
  return {
    ...schema,
    properties: Object.fromEntries(Object.entries(schema.properties ?? {}).filter(([other]) => other !== name)),
    required: (schema.required ?? []).filter((other) => other !== name),
  }
}

/** The same field under another name, where it was. Unchanged when the name is empty or taken. */
export function renameField(schema: SchemaDoc, from: string, to: string): SchemaDoc {
  if (!to || to === from || Object.hasOwn(schema.properties ?? {}, to)) return schema
  return {
    ...schema,
    properties: Object.fromEntries(Object.entries(schema.properties ?? {}).map(([name, field]) => [name === from ? to : name, field])),
    required: (schema.required ?? []).map((name) => (name === from ? to : name)),
  }
}

export function uniqueField(schema: SchemaDoc, name: string): string {
  const taken = (candidate: string) => Object.hasOwn(schema.properties ?? {}, candidate)
  if (!taken(name)) return name
  let n = 2
  while (taken(`${name}_${n}`)) n++
  return `${name}_${n}`
}

const MAX_DEPTH = 6 // workflow_engine/schemas.py

/**
 * What a step outputs, written in the skill subset so a skill can take it whole: every field of every object is listed,
 * since a skill refuses a field it doesn't declare. Null when the subset can't say it (a free-form object, several
 * possible shapes, too deep).
 */
export function asSkillSchema(source: JsonSchema | undefined, root: JsonSchema, depth = 1): SchemaDoc | null {
  if (!source || depth > MAX_DEPTH) return null
  const schema = resolve(source, root)
  const about = schema.description ?? source.description
  const described = (found: SchemaDoc): SchemaDoc => (about ? { ...found, description: about } : found)
  const choices = schema.enum ?? ('const' in schema ? [schema.const] : undefined)
  if (choices) return choices.every((value) => typeof value === 'string') ? described({ type: 'string', enum: choices }) : null
  if (schema.type === 'string' || schema.type === 'integer' || schema.type === 'number' || schema.type === 'boolean')
    return described({ type: schema.type })
  if (schema.type === 'array') {
    const items = asSkillSchema(schema.items, root, depth + 1)
    return items && described({ type: 'array', items })
  }
  if (schema.type !== 'object' || !schema.properties) return null
  const properties: Record<string, SchemaDoc> = {}
  for (const [name, field] of Object.entries(schema.properties)) {
    const found = asSkillSchema(field, root, depth + 1)
    if (!found) return null
    properties[name] = found
  }
  return described({
    type: 'object',
    properties,
    required: Object.keys(properties).filter((name) => !mayBeNull(schema, name)),
  })
}

/** A field that may arrive as null: it says so, or (a skill's output) it is optional. A tool's field with a default is
 * optional in its schema but always present. */
function mayBeNull(object: JsonSchema, name: string): boolean {
  const field = object.properties?.[name] ?? {}
  if (field.anyOf?.some((option) => option.type === 'null')) return true
  return !(object.required ?? []).includes(name) && !('default' in field)
}

/** Something an earlier step (or the run, or the loop) provides, that a new input field can be made from. */
export interface SourceField {
  reference: string // "$steps.article.output.title"
  label: string // "article › title"
  type: string
  name: string // the field's name
  schema: SchemaDoc
  optional: boolean // it may be null, so the field must accept null
}

/** Everything in scope at `place` that a skill input can take whole, nearest step first. */
export function sourceFields(document: WorkflowDoc, place: Place, catalog: Catalog): SourceField[] {
  const here = '\u0000here'
  const { steps, item } = sourcesBefore(insertStep(document, { id: here, type: 'tool' }, place), here)
  const found: SourceField[] = []
  const add = (reference: string, label: string, name: string, schema: JsonSchema | undefined, root: JsonSchema, optional: boolean) => {
    const taken = asSkillSchema(schema, root)
    if (taken) found.push({ reference, label, type: typeText(resolve(schema, root)), name, schema: taken, optional })
  }
  const fields = (prefix: string, label: string, root: JsonSchema, optional: boolean) => {
    const top = resolve(root, root)
    for (const [name, field] of Object.entries(top.properties ?? {}))
      add(`${prefix}.${name}`, `${label} › ${name}`, name, field, root, optional || mayBeNull(top, name))
  }
  if (item && place.parent !== null) {
    const schema = catalog.itemOf(place.parent)
    if (schema) {
      add('$item', 'this item', 'item', schema, schema, false)
      fields('$item', 'this item', schema, false)
    }
  }
  const conditional = new Set(
    (document.steps ?? []).flatMap((step) => [step, ...(step.steps ?? [])]).filter((step) => step.when).map((step) => step.id),
  )
  for (const id of [...steps].reverse()) {
    const schema = catalog.outputOf(id)
    if (schema) fields(`$steps.${id}.output`, id, schema, conditional.has(id)) // a skipped step's output is null
  }
  for (const input of document.inputs ?? [])
    add(`$input.${input.name}`, `run input › ${input.name}`, input.name, { type: input.type }, {}, input.required === false)
  return found
}
