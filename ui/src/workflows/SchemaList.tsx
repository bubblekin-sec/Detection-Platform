import type { SchemaDoc } from './definitions'

function schemaType(schema: SchemaDoc): string {
  if (schema.type === 'array') return `list of ${schema.items ? schemaType(schema.items) : 'items'}`
  return schema.type ?? 'any'
}

function bounds(schema: SchemaDoc): string[] {
  const found: string[] = []
  if (schema.enum) found.push(`one of ${schema.enum.map((value) => String(value)).join(', ')}`)
  if (schema.minimum !== undefined) found.push(`≥ ${schema.minimum}`)
  if (schema.maximum !== undefined) found.push(`≤ ${schema.maximum}`)
  if (schema.maxLength !== undefined) found.push(`at most ${schema.maxLength} characters`)
  if (schema.maxItems !== undefined) found.push(`at most ${schema.maxItems} items`)
  return found
}

/** A JSON Schema as nested fields: name · type · required · bounds. */
export function SchemaFields({ schema }: { schema: SchemaDoc | undefined }) {
  const object = schema?.type === 'array' ? schema.items : schema
  const properties = object?.properties
  if (!properties) return <p className="muted">{schema ? schemaType(schema) : 'Not set'}</p>
  const required = new Set(object?.required ?? [])
  return (
    <ul className="schema-fields">
      {Object.entries(properties).map(([name, field]) => (
        <li key={name}>
          <code>{name}</code> <span className="muted">{schemaType(field)}</span>
          {required.has(name) && <span className="muted"> · required</span>}
          {bounds(field).length > 0 && <span className="muted"> · {bounds(field).join(', ')}</span>}
          {field.description && <div className="small muted">{field.description}</div>}
          {(field.properties || field.items?.properties) && <SchemaFields schema={field} />}
        </li>
      ))}
    </ul>
  )
}
