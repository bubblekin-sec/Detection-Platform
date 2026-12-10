import { useRef, useState } from 'react'

import type { Draft } from '../api'
import { plural } from '../format'
import { Composer, Transcript } from './AssistantConversation'
import { allSteps, type WorkflowDoc } from './definitions'
import { DocumentChanges } from './DocumentChanges'
import { TriggerChange } from './DraftApproval'
import { unsavedSkillDrafts } from './drafts'
import { changesTo, isEmpty, parseWorkflow, type ProposedChange } from './proposal'
import type { Assistant, Reply } from './useAssistant'

const EXAMPLES = ['Add a step that sums up the result for a SOC analyst.', 'What does this workflow do, and what could go wrong?']

/**
 * The assistant beside the canvas. It is sent the workflow as it is in the editor; what it drafts comes back as a
 * proposed change to preview on the canvas and apply as one undoable edit. Saving stays the person's step.
 */
export function AssistantPanel({
  assistant,
  document,
  saved,
  latest,
  isNew,
  selected,
  onClearSelected,
  problems,
  isApplied,
  previewing,
  onPreview,
  onApply,
  onReviewSkill,
  onNavigate,
}: {
  assistant: Assistant
  document: WorkflowDoc // as it is on the canvas now
  saved: WorkflowDoc | null // the latest saved version
  latest: number | null
  isNew: boolean // never saved: a proposal may name it
  selected: string | null
  onClearSelected: () => void
  problems: number
  isApplied: (draftId: number) => boolean // in this editor, and not undone since
  previewing: number | null
  onPreview: (draft: Draft | null) => void
  onApply: (draft: Draft) => void
  onReviewSkill: (draft: Draft) => void // opens it in the skill form beside the canvas
  onNavigate: (href: string) => void
}) {
  const input = useRef<HTMLTextAreaElement>(null)
  const { entries, setMessage, startOver } = assistant
  // The reply's draft of this workflow. One never saved may be renamed by its draft, but only when that is the one
  // workflow the reply drafted and nothing by that name exists: another workflow is never a change to this one.
  const proposalOf = (reply: Reply) => {
    const workflows = reply.drafts.filter((draft) => draft.kind === 'workflow')
    const same = workflows.find((draft) => draft.slug === document.slug)
    return same ?? (isNew && workflows.length === 1 && workflows[0].base_version === null ? workflows[0] : null)
  }
  const newest = entries.findLastIndex((entry) => entry.role === 'assistant' && entry.done && proposalOf(entry) !== null)

  return (
    <div className="assistant-panel">
      <p className="muted small">
        It sees this workflow as it is now, unsaved changes included
        {selected && (
          <>
            , and that you have <code>{selected}</code> selected (
            <button type="button" className="link-button" onClick={onClearSelected}>
              clear
            </button>
            )
          </>
        )}
        {problems > 0 && `, with ${plural(problems, 'problem')}`}. Nothing changes until you apply it, and nothing runs
        until you save.
      </p>
      {entries.length === 0 ? (
        <div className="assistant-empty muted">
          <p>Say what to add or change, or ask about the workflow. For example:</p>
          <ul className="plain-list">
            {EXAMPLES.map((example) => (
              <li key={example}>
                <button
                  type="button"
                  className="link-button"
                  onClick={() => {
                    setMessage(example)
                    input.current?.focus()
                  }}
                >
                  {example}
                </button>
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <Transcript
          assistant={assistant}
          onNavigate={onNavigate}
          proposal={(index, reply) => {
            const draft = proposalOf(reply)
            const skills = reply.drafts.filter((candidate) => candidate.kind === 'skill')
            if (!draft && skills.length === 0) return null
            const asked = entries[index - 1]
            return {
              drafts: [...(draft ? [draft.id] : []), ...skills.map((skill) => skill.id)],
              card: (
                <>
                  {skills.length > 0 && <SkillDrafts drafts={skills} onReview={onReviewSkill} />}
                  {draft && <Proposal
                  draft={draft}
                  skills={unsavedSkillDrafts(draft, reply.drafts)}
                  document={document}
                  base={asked?.role === 'user' ? parseWorkflow(asked.base) : null}
                  saved={saved}
                  latest={latest}
                  current={index === newest}
                  applied={isApplied(draft.id) ? 'here' : reply.applied?.includes(draft.id) ? 'saved' : null}
                  previewing={previewing === draft.id}
                  onPreview={onPreview}
                  onApply={onApply}
                  onAskAgain={
                    asked?.role === 'user' && !assistant.waiting ? () => void assistant.send(asked.text, true) : null
                  }
                />}
                </>
              ),
            }
          }}
        />
      )}
      <Composer assistant={assistant} inputRef={input} rows={3} />
      {entries.length > 0 && (
        <button
          type="button"
          className="link-button"
          onClick={() => {
            if (startOver()) onPreview(null) // its card is gone with the conversation
          }}
        >
          New conversation
        </button>
      )}
    </div>
  )
}

/** The skills a reply drafted, each opening in the form beside the canvas to read and save. */
function SkillDrafts({ drafts, onReview }: { drafts: Draft[]; onReview: (draft: Draft) => void }) {
  return (
    <section className="proposal" aria-label="Skill drafts">
      <h3 className="small">{drafts.length === 1 ? 'Skill draft' : 'Skill drafts'}</h3>
      <ul className="plain-list">
        {drafts.map((draft) => {
          const saved = draft.latest_version !== draft.base_version // by this draft or otherwise, since it was made
          return (
            <li key={draft.id} className="draft-row">
              <div>
                <p>
                  <code>{draft.slug}</code>{' '}
                  <span className="muted">
                    · {saved ? `version ${draft.latest_version} saved since` : draft.base_version === null ? 'new, not saved' : `changes version ${draft.base_version}, not saved`}
                  </span>
                </p>
                {draft.note && <p className="muted small">{draft.note}</p>}
              </div>
              <button type="button" className={saved ? 'secondary' : undefined} onClick={() => onReview(draft)}>
                Review
              </button>
            </li>
          )
        })}
      </ul>
    </section>
  )
}

/** One proposed change: what it does to the workflow as it is now, and the way to preview and apply it. */
function Proposal({
  draft,
  skills,
  document,
  base,
  saved,
  latest,
  current,
  applied,
  previewing,
  onPreview,
  onApply,
  onAskAgain,
}: {
  draft: Draft
  skills: Draft[] // skill drafts it uses that nobody has saved yet
  document: WorkflowDoc
  base: WorkflowDoc | null // the workflow when the person asked
  saved: WorkflowDoc | null
  latest: number | null
  current: boolean // the newest proposal: an older one is only a record
  applied: 'here' | 'saved' | null // in this editor and not undone, or before a save
  previewing: boolean
  onPreview: (draft: Draft | null) => void
  onApply: (draft: Draft) => void
  onAskAgain: (() => void) | null
}) {
  const proposed = draft.document as WorkflowDoc
  const heading = useRef<HTMLHeadingElement>(null)
  const [lines, setLines] = useState(false)
  const unsaved = skills.filter((skill) => skill.base_version === null)
  const changed = skills.filter((skill) => skill.base_version !== null)
  const change = changesTo(document, proposed)
  const onCanvas = isEmpty(change)
  const since = base && !onCanvas ? changesTo(base, document) : null
  const yours = since ? [...since.added, ...since.changed, ...since.moved, ...since.removed, ...since.settings] : []
  const overtaken = applied !== null && !onCanvas // the edits since are the person's own: nothing left to apply
  let status = 'Not applied'
  if (applied === 'saved') status = 'Applied and saved'
  else if (onCanvas) status = applied ? 'On the canvas, not saved' : 'The same as your workflow now'
  else if (overtaken) status = 'Applied; the canvas has changed since'
  else if (!current) status = 'Not applied; a later change replaced it'
  return (
    <section className="proposal" aria-label="Proposed change">
      <h3 className="small" tabIndex={-1} ref={heading}>
        Proposed change <span className="muted">· {status}</span>
      </h3>
      {draft.note && <p className="small">Its note: “{draft.note}”</p>}
      {!onCanvas && !overtaken && <Summary change={change} proposed={proposed} />}
      {unsaved.length > 0 && (
        <p className="warning small">
          <strong>Save {unsaved.length === 1 ? 'its new skill' : 'its new skills'} first:</strong>{' '}
          {unsaved.map((skill) => skill.slug).join(', ')}, above. You can apply the change now, but saving the workflow is
          refused until then.
        </p>
      )}
      {changed.length > 0 && (
        <p className="warning small">
          It goes with a change to {changed.map((skill) => `${skill.slug} (version ${skill.base_version})`).join(', ')},
          above. Until you save that too, the workflow runs the version there is.
        </p>
      )}
      {current && !onCanvas && !overtaken && (
        <>
          {change.settings.includes('trigger') && <TriggerChange document={proposed} base={saved} latest={latest} />}
          {yours.length > 0 && (
            <p className="warning small">
              You changed {yours.join(', ')} since asking. Applying puts the proposal in place of the whole workflow, so
              those edits go; Undo brings them back.
            </p>
          )}
          <div className="form-actions">
            <button
              type="button"
              onClick={() => {
                onApply(draft)
                heading.current?.focus() // this button goes once the change is on the canvas
              }}
            >
              {yours.length > 0 ? 'Apply anyway' : 'Apply'}
            </button>
            <button
              type="button"
              className="secondary"
              aria-pressed={previewing}
              onClick={() => onPreview(previewing ? null : draft)}
            >
              Preview on canvas
            </button>
            {yours.length > 0 && onAskAgain && (
              <button type="button" className="secondary" onClick={onAskAgain}>
                Ask again with my changes
              </button>
            )}
          </div>
          <details onToggle={(event) => setLines(event.currentTarget.open)}>
            <summary className="small">Line by line</summary>
            {lines && <DocumentChanges before={document as Record<string, unknown>} after={draft.document} />}
          </details>
        </>
      )}
    </section>
  )
}

function Summary({ change, proposed }: { change: ProposedChange; proposed: WorkflowDoc }) {
  // What a step runs beside its id: the model chose the id, which needn't say what the step does.
  const runs = new Map(allSteps(proposed).map((step) => [step.id, step.tool ?? step.skill ?? 'a loop']))
  const steps = (ids: string[]) =>
    ids.map((id, index) => (
      <span key={id}>
        {index > 0 && ', '}
        <code>{id}</code>
        {runs.has(id) && runs.get(id) !== id && ` (${runs.get(id)})`}
      </span>
    ))
  return (
    <ul className="plain-list small">
      {change.added.length > 0 && <li>Adds {steps(change.added)}</li>}
      {change.changed.length > 0 && <li>Changes {steps(change.changed)}</li>}
      {change.moved.length > 0 && <li>Moves {steps(change.moved)}</li>}
      {change.removed.length > 0 && <li>Removes {steps(change.removed)}</li>}
      {change.settings.length > 0 && <li>Changes the workflow's {change.settings.join(', ')}</li>}
    </ul>
  )
}
