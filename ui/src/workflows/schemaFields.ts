import type { DefinitionSummary, ToolInfo } from '../api'
import type { SkillDoc, StepDoc } from './definitions'

/**
 * Reads JSON Schemas (a tool's pydantic schema with `$defs`, a skill's inline schema) for the canvas's source picker:
 * which fields an output has and what type each is. A hint for choosing a reference; the API decides what is valid.
 */

export interface JsonSchema {
  type?: string | string[]
  description?: string
  properties?: Record<string, JsonSchema>
  required?: string[]
  items?: JsonSchema
  enum?: unknown[]
  anyOf?: JsonSchema[]
  $ref?: string
  $defs?: Record<string, JsonSchema>
  default?: unknown
  const?: unknown
}

/** A schema with its `$ref` followed and a nullable `anyOf` ([X, null]) reduced to X. */
export function resolve(schema: JsonSchema | undefined, root: JsonSchema): JsonSchema {
  let current = schema ?? {}
  for (let hops = 0; hops < 10; hops++) {
    if (current.$ref?.startsWith('#/$defs/')) {
      current = root.$defs?.[current.$ref.slice('#/$defs/'.length)] ?? {}
      continue
    }
    const options = current.anyOf?.filter((option) => option.type !== 'null')
    if (options?.length === 1) {
      current = { ...options[0], description: current.description ?? options[0].description }
      continue
    }
    break
  }
  return current
}

export function typeText(schema: JsonSchema): string {
  if (Array.isArray(schema.type)) return schema.type.filter((type) => type !== 'null').join(' or ')
  if (schema.type) return schema.type
  if (schema.anyOf) return 'any of several'
  return 'any'
}

/** The schema at `path` inside an output (`[]` is the whole output), or null where the schema doesn't say. */
export function schemaAt(root: JsonSchema, path: string[]): JsonSchema | null {
  let current = resolve(root, root)
  for (const part of path) {
    const next = current.properties?.[part]
    if (!next) return null
    current = resolve(next, root)
  }
  return current
}

export interface Field {
  path: string[]
  type: string
  enum?: unknown[]
}

/** The output itself and its fields, two levels deep, in schema order. */
export function fieldsOf(root: JsonSchema, depth = 2): Field[] {
  const top = resolve(root, root)
  const found: Field[] = [{ path: [], type: typeText(top), enum: top.enum }]
  const walk = (schema: JsonSchema, path: string[]) => {
    if (path.length >= depth) return
    for (const [name, child] of Object.entries(schema.properties ?? {})) {
      const resolved = resolve(child, root)
      found.push({ path: [...path, name], type: typeText(resolved), enum: resolved.enum })
      walk(resolved, [...path, name])
    }
  }
  walk(top, [])
  return found
}

/** `schema` with each reference replaced by what it names, so it can sit inside another schema; a model that refers to
 * itself is left untyped where it repeats. */
export function inlined(schema: JsonSchema, root: JsonSchema, within: string[] = []): JsonSchema {
  if (schema.$ref !== undefined) {
    const { $ref, ...beside } = schema
    if (within.includes($ref)) return {}
    return { ...inlined(root.$defs?.[$ref.replace('#/$defs/', '')] ?? {}, root, [...within, $ref]), ...beside }
  }
  const { $defs: _defs, ...found } = schema
  const inner = (child: JsonSchema) => inlined(child, root, within)
  if (found.properties) found.properties = Object.fromEntries(Object.entries(found.properties).map(([name, child]) => [name, inner(child)]))
  if (found.items) found.items = inner(found.items)
  if (found.anyOf) found.anyOf = found.anyOf.map(inner)
  return found
}

const orNull = (schema: JsonSchema): JsonSchema => ({ anyOf: [schema, { type: 'null' }] })

/**
 * What a for_each step outputs (workflow_engine/definitions.py), given its item's schema and each sub-step's output
 * ({} where it isn't known). A failed item lacks the outputs it didn't reach. `traces`: it has an agent sub-step.
 */
export function forEachOutput(item: JsonSchema, outputs: Record<string, JsonSchema>, traces: boolean): JsonSchema {
  const properties: Record<string, JsonSchema> = {
    index: { type: 'integer' },
    item,
    status: { type: 'string', enum: ['succeeded', 'failed'] },
    error: orNull({ type: 'string' }),
    outputs: {
      type: 'object',
      properties: Object.fromEntries(Object.entries(outputs).map(([id, output]) => [id, orNull(output)])),
      required: Object.keys(outputs),
    },
    ...(traces && { traces: { type: 'object' } }),
  }
  return {
    type: 'object',
    required: ['items', 'succeeded', 'failed'],
    properties: {
      items: { type: 'array', items: { type: 'object', properties, required: Object.keys(properties) } },
      succeeded: { type: 'integer' },
      failed: { type: 'integer' },
    },
  }
}

/** What the canvas knows about tools and skills: the palette and the schemas behind the source picker. */
export interface Catalog {
  tools: Map<string, ToolInfo>
  skills: DefinitionSummary[]
  skillDoc: (slug: string) => SkillDoc | undefined
  outputOf: (stepId: string) => JsonSchema | null // what a step outputs, where the schemas say
  itemOf: (forEachId: string) => JsonSchema | null // what a for_each's $item is
}

/** The input schema a step's tool or skill declares, with its `$defs` kept for resolving. */
export function inputSchemaOf(step: StepDoc, catalog: Catalog): JsonSchema | null {
  if (step.type === 'tool') return (step.tool && (catalog.tools.get(step.tool)?.input_schema as JsonSchema)) || null
  if (step.type === 'skill' || step.type === 'agent') return (step.skill && (catalog.skillDoc(step.skill)?.input_schema as JsonSchema)) || null
  return null
}
