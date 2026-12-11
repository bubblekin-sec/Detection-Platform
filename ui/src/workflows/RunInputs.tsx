import type { WorkflowInputDoc } from './definitions'
import type { RunValues } from './runInput'

/** One field per run input, with its type, whether it is required and its error. Controlled: the caller keeps the values. */
export function RunInputs({
  inputs,
  values,
  errors: fieldErrors,
  onChange,
}: {
  inputs: WorkflowInputDoc[]
  values: RunValues
  errors: Record<string, string>
  onChange: (values: RunValues) => void
}) {
  return (
    <>
      {inputs.length === 0 && <p className="muted">This workflow takes no input.</p>}
      <div className="run-fields">
        {inputs.map((input) => {
          const id = `run-input-${input.name}`
          const error = fieldErrors[input.name]
          const hint = [input.type, input.required === false ? 'optional' : 'required', input.description].filter(Boolean).join(' · ')
          return (
            <div className="field" key={input.name}>
              {input.type === 'boolean' ? (
                <label>
                  <input
                    id={id}
                    type="checkbox"
                    checked={values[input.name] === true}
                    onChange={(event) => onChange({ ...values, [input.name]: event.target.checked })}
                  />{' '}
                  {input.name}
                </label>
              ) : (
                <>
                  <label htmlFor={id}>{input.name}</label>
                  {input.type === 'array' || input.type === 'object' ? (
                    <textarea
                      id={id}
                      className="code-input"
                      rows={3}
                      value={String(values[input.name] ?? '')}
                      aria-invalid={error ? true : undefined}
                      aria-describedby={`${id}-hint${error ? ` ${id}-error` : ''}`}
                      onChange={(event) => onChange({ ...values, [input.name]: event.target.value })}
                    />
                  ) : (
                    <input
                      id={id}
                      inputMode={input.type === 'integer' || input.type === 'number' ? 'numeric' : undefined}
                      value={String(values[input.name] ?? '')}
                      aria-invalid={error ? true : undefined}
                      aria-describedby={`${id}-hint${error ? ` ${id}-error` : ''}`}
                      onChange={(event) => onChange({ ...values, [input.name]: event.target.value })}
                    />
                  )}
                </>
              )}
              <span className="muted small" id={`${id}-hint`}>
                {hint}
              </span>
              {error && (
                <p className="field-error" id={`${id}-error`}>
                  {error}
                </p>
              )}
            </div>
          )
        })}
      </div>
    </>
  )
}
