import type { Draft } from '../api'
import { draftHref } from './drafts'

/** Says which skill drafts to save before this workflow draft, each opening in a new tab. */
export function SaveSkillsFirst({ drafts }: { drafts: Draft[] }) {
  if (drafts.length === 0) return null
  return (
    <div className="banner banner-info" role="note">
      <p className="warning">
        <strong>Save {drafts.length === 1 ? 'its skill' : 'its skills'} first.</strong> This workflow runs{' '}
        {drafts.length === 1 ? 'a skill' : 'skills'} the assistant drafted alongside it, not saved yet.
      </p>
      <ul>
        {drafts.map((draft) => (
          <li key={draft.id}>
            <a href={draftHref(draft)} target="_blank" rel="noreferrer">
              Skill draft #{draft.id}: {draft.slug}
            </a>
            {draft.base_version === null
              ? ' (a new skill: saving this workflow is refused until it is saved)'
              : ` (a change to version ${draft.base_version}: saved before it, this workflow runs version ${draft.base_version})`}
          </li>
        ))}
      </ul>
    </div>
  )
}

/** What saving an assistant draft does, and whether a version saved since the draft was made would lose its changes. */
export function DraftBanner({
  noun,
  draft,
  latest,
  versionHref,
}: {
  noun: string // what the draft is: "workflow", "skill", "data query"
  draft: Draft
  latest: number | null
  versionHref: (version: number) => string
}) {
  const note = draft.note ? ` Its note: “${draft.note}”` : ''
  if (latest === null) {
    return (
      <p className="banner banner-info">
        Draft #{draft.id} from the library assistant. Not saved yet: nothing runs until you save it as version 1.{note}
      </p>
    )
  }
  const base = draft.base_version
  const newer = base !== null && latest > base
  return (
    <div className="banner banner-info">
      <p>
        Draft #{draft.id} from the library assistant
        {base !== null ? `, made from version ${base}` : ''}. Saving makes version {latest + 1} and replaces the whole
        {noun} with what is below.{note}{' '}
        <a href={versionHref(base ?? latest)} target="_blank" rel="noreferrer">
          View version {base ?? latest}
        </a>
      </p>
      {newer && (
        <p className="warning">
          <strong>Version {latest} was saved after this draft was made</strong>; saving drops its changes unless you merge
          them.
        </p>
      )}
      {base === null && (
        <p className="warning">
          <strong>This {noun} was new when the draft was made</strong>; version {latest} was saved since, and
          saving replaces it.
        </p>
      )}
    </div>
  )
}
