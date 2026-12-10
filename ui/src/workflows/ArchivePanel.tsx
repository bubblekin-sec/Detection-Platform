import { useEffect, useRef, useState } from 'react'

import { archiveDefinition, describeError, restoreDefinition, type DefinitionKind, type DefinitionVersion } from '../api'
import { formatDate } from '../format'
import type { WorkflowDoc } from './definitions'

/** Asks before archiving a workflow or skill, saying what stops and what stays. */
export function ArchivePanel({
  definition,
  kind,
  usedBy,
  onDone,
  onCancel,
}: {
  definition: DefinitionVersion // the latest version
  kind: DefinitionKind
  usedBy: string[] // a skill's workflows, which have to let go of it first
  onDone: (archived: DefinitionVersion) => void
  onCancel: () => void
}) {
  const { busy, error, run } = useAction(() => archiveDefinition(kind, definition.slug), onDone)
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => heading.current?.focus(), [])
  const trigger = (definition.document as WorkflowDoc).trigger?.type ?? 'manual'
  return (
    <section className="panel" aria-labelledby="archive-heading">
      <h2 id="archive-heading" tabIndex={-1} ref={heading}>
        Archive this {kind}?
      </h2>
      {usedBy.length > 0 ? (
        <p>
          It can't be archived while a workflow uses it: {usedBy.join(', ')}. Change or archive{' '}
          {usedBy.length === 1 ? 'that workflow' : 'those workflows'} first.
        </p>
      ) : kind === 'workflow' ? (
        <p>
          It leaves the library and can't be run or changed until it is restored.
          {trigger !== 'manual' && <strong> It stops starting by itself.</strong>} Runs already queued carry on. Its
          versions and runs are kept.
        </p>
      ) : (
        <p>It leaves the library, and no workflow can use it until it is restored. Its versions are kept.</p>
      )}
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      <div className="form-actions">
        {usedBy.length === 0 && (
          <button type="button" onClick={run} disabled={busy}>
            {busy ? 'Archiving…' : 'Archive'}
          </button>
        )}
        <button type="button" className="secondary" onClick={onCancel}>
          {usedBy.length === 0 ? 'Cancel' : 'Close'}
        </button>
      </div>
    </section>
  )
}

/** On an archived definition's page: who archived it and when, and the way back. */
export function ArchivedBanner({
  definition,
  kind,
  onDone,
}: {
  definition: DefinitionVersion
  kind: DefinitionKind
  onDone: (restored: DefinitionVersion) => void
}) {
  const { busy, error, run } = useAction(() => restoreDefinition(kind, definition.slug), onDone)
  return (
    <div className="banner banner-info">
      <p>
        <strong>Archived</strong> {formatDate(definition.archived_at!)} by {definition.archived_by}. It can't be{' '}
        {kind === 'workflow' ? 'run or changed, and its trigger is off,' : 'changed or used in a workflow'} until it is
        restored.{' '}
        {(definition.document as WorkflowDoc).trigger?.type === 'schedule' &&
          'Restoring turns its schedule back on: if it runs today and a time has passed, a run starts at once. '}
        <button type="button" className="link-button" onClick={run} disabled={busy}>
          {busy ? 'Restoring…' : 'Restore'}
        </button>
      </p>
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
    </div>
  )
}

function useAction(action: () => Promise<DefinitionVersion>, onDone: (result: DefinitionVersion) => void) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  async function run() {
    setBusy(true)
    setError(null)
    try {
      onDone(await action())
    } catch (failure) {
      setError(describeError(failure))
      setBusy(false)
    }
  }
  return { busy, error, run: () => void run() }
}
