import { useId, useState } from 'react'

import type { SchemaDoc } from './definitions'
import {
  addField,
  FIELD_KINDS,
  ITEM_KINDS,
  kindOf,
  removeField,
  renameField,
  setField,
  setRequired,
  uniqueField,
  withKind,
  type FieldKind,
} from './schemaEdit'
import { SchemaFields } from './SchemaList'
import { useDraft } from './useDraft'

const NESTED = 2 // levels of objects edited in place; deeper ones are shown, and edited as JSON

/**
 * The fields of an object in a skill's schema, each with its name, type, whether it is required and what it means; an
 * object's or a list's own fields nest beneath. `label` names the group ("Input", "each entry of iocs").
 */
export function SchemaEditor({
  schema,
  label,
  onChange,
  onRename,
  level = 0,
}: {
  schema: SchemaDoc
  label: string
  onChange: (next: SchemaDoc) => void
  onRename?: (from: string, to: string) => void
  level?: number
}) {
  const fields = Object.entries(schema.properties ?? {})
  const required = new Set(schema.required ?? [])
  return (
    <div className="schema-editor" role="group" aria-label={`Fields of ${label}`}>
      {fields.length === 0 && <p className="muted small">No fields yet.</p>}
      {fields.map(([name, field], index) => (
        <FieldRow
          key={index}
          name={name}
          field={field}
          required={required.has(name)}
          level={level}
          onChange={(next) => onChange(setField(schema, name, next))}
          onRequired={(value) => onChange(setRequired(schema, name, value))}
          onRemove={() => onChange(removeField(schema, name))}
          onRename={(to) => {
            const next = renameField(schema, name, to)
            if (next === schema) return false
            onChange(next)
            onRename?.(name, to)
            return true
          }}
        />
      ))}
      <button
        type="button"
        className="secondary"
        onClick={() => onChange(addField(schema, uniqueField(schema, 'field'), { type: 'string' }))}
      >
        Add a field{level > 0 ? ` to ${label}` : ''}
      </button>
    </div>
  )
}

function FieldRow({
  name,
  field,
  required,
  level,
  onChange,
  onRequired,
  onRemove,
  onRename,
}: {
  name: string
  field: SchemaDoc
  required: boolean
  level: number
  onChange: (next: SchemaDoc) => void
  onRequired: (value: boolean) => void
  onRemove: () => void
  onRename: (to: string) => boolean // false: refused (empty, or another field has it)
}) {
  const id = useId()
  const [draft, setDraft] = useDraft(name)
  const [refused, setRefused] = useState(false)
  const kind = kindOf(field)
  const itemKind = kind === 'array' ? kindOf(field.items) : null
  const apply = () => {
    const to = draft.trim()
    if (to === name) return setRefused(false)
    const done = onRename(to)
    setRefused(!done)
    if (!done) setDraft(name)
  }
  // What holds this field's own fields: the object itself, or a list's entries.
  const inner = kind === 'object' ? field : itemKind === 'object' ? field.items! : null
  const setInner = (next: SchemaDoc) => onChange(kind === 'object' ? next : { ...field, items: next })
  const innerLabel = kind === 'object' ? name : `each entry of ${name}`
  const unsupported = kind === null || (kind === 'array' && (itemKind === null || itemKind === 'array'))
  return (
    <fieldset className="schema-field">
      <legend className="visually-hidden">Field {name}</legend>
      <div className="schema-field-row">
        <div className="field">
          <label htmlFor={`${id}-name`}>Name</label>
          <input
            id={`${id}-name`}
            className="code-input"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onBlur={apply}
            onKeyDown={(event) => event.key === 'Enter' && (event.preventDefault(), apply())}
            aria-describedby={refused ? `${id}-refused` : undefined}
          />
        </div>
        {unsupported ? (
          <p className="muted small">{field.type === 'array' ? 'A list of lists' : `Type ${field.type ?? 'unknown'}`}: edit it as JSON.</p>
        ) : (
          <div className="field">
            <label htmlFor={`${id}-type`}>Type</label>
            <select id={`${id}-type`} value={kind!} onChange={(event) => onChange(withKind(field, event.target.value as FieldKind))}>
              {Object.entries(FIELD_KINDS).map(([value, text]) => (
                <option key={value} value={value}>
                  {text}
                </option>
              ))}
            </select>
          </div>
        )}
        {kind === 'array' && !unsupported && (
          <div className="field">
            <label htmlFor={`${id}-items`}>List of</label>
            <select
              id={`${id}-items`}
              value={itemKind!}
              onChange={(event) => onChange({ ...field, items: withKind(field.items!, event.target.value as FieldKind) })}
            >
              {Object.entries(ITEM_KINDS).map(([value, text]) => (
                <option key={value} value={value}>
                  {text}
                </option>
              ))}
            </select>
          </div>
        )}
        <label className="inline-label">
          <input type="checkbox" checked={required} onChange={(event) => onRequired(event.target.checked)} /> Required
        </label>
        <button type="button" className="link-button" onClick={onRemove} aria-label={`Remove ${name}`}>
          Remove
        </button>
      </div>
      {refused && (
        <p className="field-error" id={`${id}-refused`} role="alert">
          A field needs a name no other field here has.
        </p>
      )}
      {kind === 'enum' && <Choices field={field} label={name} onChange={onChange} />}
      {itemKind === 'enum' && <Choices field={field.items!} label={name} onChange={(items) => onChange({ ...field, items })} />}
      <div className="field">
        <label htmlFor={`${id}-about`}>What it is</label>
        <input
          id={`${id}-about`}
          value={field.description ?? ''}
          placeholder="Told to the model with the field"
          onChange={(event) => {
            const { description: _description, ...rest } = field
            onChange(event.target.value ? { ...rest, description: event.target.value } : rest)
          }}
        />
      </div>
      {inner &&
        (level < NESTED ? (
          <SchemaEditor schema={inner} label={innerLabel} onChange={setInner} level={level + 1} />
        ) : (
          <div>
            <p className="muted small">Fields of {innerLabel} (edit these as JSON):</p>
            <SchemaFields schema={inner} />
          </div>
        ))}
    </fieldset>
  )
}

/** The values a "One of…" field allows, one per line. */
function Choices({ field, label, onChange }: { field: SchemaDoc; label: string; onChange: (next: SchemaDoc) => void }) {
  const id = useId()
  const [draft, setDraft] = useDraft((field.enum ?? []).join('\n'))
  return (
    <div className="field">
      <label htmlFor={id}>Allowed values of {label}, one per line</label>
      <textarea
        id={id}
        className="code-input"
        rows={3}
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
        onBlur={() => onChange({ ...field, enum: [...new Set(draft.split('\n').map((line) => line.trim()).filter(Boolean))] })}
      />
    </div>
  )
}
