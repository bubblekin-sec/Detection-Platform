import { useEffect, useRef } from 'react'

import type { ToolInfo } from '../api'
import { EditChanges } from './DocumentChanges'
import type { SourceField } from './schemaEdit'
import { isSkillDirty, type SkillEdit, type SkillProblem } from './skillEdit'
import { SkillForm } from './SkillForm'

/**
 * The skill form in the column beside the canvas. Saving makes the skill's next version at once (other workflows run it
 * from their next run), then adds or updates its step as one canvas edit; the workflow itself stays unsaved.
 */
export function SkillPanel({
  edit,
  workflow,
  sources,
  tools,
  problems,
  failure,
  saving,
  onChange,
  onSave,
  onClose,
}: {
  edit: SkillEdit
  workflow: string | undefined // this workflow's slug: it isn't one of the "other" users
  sources: SourceField[]
  tools: ToolInfo[] | null
  problems: SkillProblem[]
  failure: string | null
  saving: boolean
  onChange: (update: (edit: SkillEdit) => SkillEdit) => void // from the edit as it is, so two in one event both count
  onSave: () => void
  onClose: () => void
}) {
  const first = useRef<HTMLInputElement>(null)
  const problemsHeading = useRef<HTMLHeadingElement>(null)
  useEffect(() => first.current?.focus(), [])
  useEffect(() => {
    if (problems.length > 0) problemsHeading.current?.focus()
  }, [problems])
  const others = edit.usedBy.filter((slug) => slug !== workflow)
  const next = (edit.saved?.version ?? 0) + 1
  const adds = edit.target !== null && 'place' in edit.target
  return (
    <section className="panel canvas-inspector skill-panel" aria-labelledby="skill-panel-heading">
      <h2 id="skill-panel-heading">
        {edit.saved ? (
          <>
            Skill <code>{edit.document.slug}</code>
          </>
        ) : (
          'New skill'
        )}
      </h2>
      <p className="muted small">
        {edit.saved
          ? `Saving makes version ${next} of the skill at once${others.length > 0 ? `: ${others.join(', ')} ${others.length === 1 ? 'runs' : 'run'} it too, from ${others.length === 1 ? 'its' : 'their'} next run` : ''}.`
          : 'One model call with the instructions below. Saving puts it in the library at once, for any workflow.'}{' '}
        Undo on the canvas doesn't take a saved skill back.
        {edit.fromAssistant && ' The assistant wrote this: read the instructions before saving, since the model follows them as written.'}
      </p>
      {edit.saved && isSkillDirty(edit) && (
        <EditChanges
          version={edit.saved.version}
          open={edit.fromAssistant}
          before={edit.saved.document as Record<string, unknown>}
          after={edit.document as Record<string, unknown>}
        />
      )}
      {(problems.length > 0 || failure) && (
        <div className="form-error">
          <h3 tabIndex={-1} ref={problemsHeading} role={failure ? 'alert' : undefined}>
            {failure ?? `${problems.length} problem${problems.length === 1 ? '' : 's'}. The skill wasn't saved.`}
          </h3>
          {problems.some((problem) => problem.path === null) && (
            <ul>
              {problems.filter((problem) => problem.path === null).map((problem) => <li key={problem.message}>{problem.message}</li>)}
            </ul>
          )}
        </div>
      )}
      <SkillForm
        document={edit.document}
        isNew={edit.saved === null}
        tools={tools}
        problems={problems}
        sources={sources}
        headingRef={first}
        onChange={(document) => onChange((current) => ({ ...current, document }))}
        onTake={(field, reference) => onChange((current) => ({ ...current, wires: { ...current.wires, [field]: reference } }))}
        onRenameInput={(from, to) =>
          onChange((current) => {
            const { [from]: wire, ...rest } = current.wires
            return wire === undefined ? current : { ...current, wires: { ...rest, [to]: wire } }
          })
        }
      />
      <div className="form-actions">
        <button type="button" onClick={onSave} disabled={saving || !isSkillDirty(edit)}>
          {saving ? 'Saving…' : `Save skill v${next}${adds ? ' and add its step' : ''}`}
        </button>
        <button type="button" className="secondary" onClick={onClose}>
          Cancel
        </button>
      </div>
    </section>
  )
}
