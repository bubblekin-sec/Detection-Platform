import type { WorkflowInputDoc, WorkflowDoc } from './definitions'
import { ApiError, describeError } from '../api'
import { describePath, splitError } from './definitions'

/** What a person typed for each run input: text, or a checkbox's state. */
export type RunValues = Record<string, string | boolean>

function convert(input: WorkflowInputDoc, raw: string | boolean | undefined): { value?: unknown; error?: string } {
  if (input.type === 'boolean') return { value: raw === true }
  const text = typeof raw === 'string' ? raw.trim() : ''
  if (text === '') return input.required === false ? {} : { error: 'Required.' }
  if (input.type === 'integer') return /^-?\d+$/.test(text) ? { value: Number(text) } : { error: 'Enter a whole number.' }
  if (input.type === 'number') return Number.isFinite(Number(text)) ? { value: Number(text) } : { error: 'Enter a number.' }
  if (input.type === 'array' || input.type === 'object') {
    try {
      return { value: JSON.parse(text) }
    } catch {
      return { error: `Enter JSON (${input.type === 'array' ? 'a list in [ ]' : 'an object in { }'}).` }
    }
  }
  return { value: text }
}

/** A run's input from what was typed, or the fields to correct first (nothing is sent with any). */
export function runInput(inputs: WorkflowInputDoc[], values: RunValues): { body: Record<string, unknown>; errors: Record<string, string> } {
  const body: Record<string, unknown> = {}
  const errors: Record<string, string> = {}
  for (const input of inputs) {
    const { value, error } = convert(input, values[input.name])
    if (error) errors[input.name] = error
    else if (value !== undefined) body[input.name] = value
  }
  return { body, errors }
}

/** A run's stored input as typed values, to start again from it. */
export function runValues(inputs: WorkflowInputDoc[], input: Record<string, unknown>): RunValues {
  const values: RunValues = {}
  for (const { name, type } of inputs) {
    const value = input[name]
    if (value === undefined || value === null) continue
    values[name] = type === 'boolean' ? value === true : typeof value === 'string' ? value : JSON.stringify(value)
  }
  return values
}

/** Why queuing a run was refused: 422 input errors under their fields, the rest (a 409 names steps) for the form. */
export function runErrors(failure: unknown, inputs: WorkflowInputDoc[], document: WorkflowDoc): { fields: Record<string, string>; form: string[] } {
  if (failure instanceof ApiError && failure.status === 422) {
    const names = new Set(inputs.map((input) => input.name))
    const fields: Record<string, string> = {}
    const form: string[] = []
    for (const error of failure.errors) {
      const { path, message } = splitError(error)
      const name = path?.startsWith('input.') ? path.slice('input.'.length) : null
      if (name !== null && names.has(name)) fields[name] ??= message
      else form.push(error)
    }
    return { fields, form }
  }
  if (failure instanceof ApiError && failure.errors.length > 0) {
    // 409: the version no longer fits its skills; name the steps rather than their positions
    return {
      fields: {},
      form: failure.errors.map((error) => {
        const { path, message } = splitError(error)
        return path ? `${describePath(document, path)}: ${message}` : message
      }),
    }
  }
  return { fields: {}, form: [`Could not queue the run: ${describeError(failure)}`] }
}
