import { useRef } from 'react'

import type { Draft } from '../api'
import { plural } from '../format'
import { Composer, Transcript } from './AssistantConversation'
import type { WorkflowDoc } from './definitions'
import { DocumentChanges } from './DocumentChanges'
import { TriggerChange } from './DraftApproval'
import { draftHref, unsavedSkillDrafts } from './drafts'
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
  applied,
  previewing,
  onPreview,
  onApply,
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
  applied: ReadonlySet<number> // drafts applied in this editor
  previewing: number | null
  onPreview: (draft: Draft | null) => void
  onApply: (draft: Draft) => void
  onNavigate: (href: string) => void
}) {
  const input = useRef<HTMLTextAreaElement>(null)
  const { entries, setMessage, startOver } = assistant
  const proposalOf = (reply: Reply) =>
    reply.drafts.filter((draft) => draft.kind === 'workflow' && (isNew || draft.slug === document.slug)).at(-1) ?? null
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
            if (!draft) return null
            const asked = entries[index - 1]
            return {
              draftId: draft.id,
              card: (
                <Proposal
                  draft={draft}
                  skills={unsavedSkillDrafts(draft, reply.drafts)}
                  document={document}
                  base={asked?.role === 'user' ? parseWorkflow(asked.base) : null}
                  saved={saved}
                  latest={latest}
                  current={index === newest}
                  applied={applied.has(draft.id)}
                  previewing={previewing === draft.id}
                  onPreview={onPreview}
                  onApply={onApply}
                  onAskAgain={
                    asked?.role === 'user' && !assistant.waiting ? () => void assistant.send(asked.text, true) : null
                  }
                />
              ),
            }
          }}
        />
      )}
      <Composer assistant={assistant} inputRef={input} rows={3} />
      {entries.length > 0 && (
        <button type="button" className="link-button" onClick={startOver}>
          New conversation
        </button>
      )}
    </div>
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
  applied: boolean
  previewing: boolean
  onPreview: (draft: Draft | null) => void
  onApply: (draft: Draft) => void
  onAskAgain: (() => void) | null
}) {
  const proposed = draft.document as WorkflowDoc
  const change = changesTo(document, proposed)
  const onCanvas = isEmpty(change)
  const since = base && !onCanvas ? changesTo(base, document) : null
  const yours = since ? [...since.added, ...since.changed, ...since.moved, ...since.removed, ...since.settings] : []
  // Undoing it takes the canvas back to where the person asked, and it can be applied again.
  const overtaken = applied && !onCanvas && yours.length > 0
  let status = 'Not applied'
  if (onCanvas) status = applied ? 'On the canvas, not saved' : 'The same as your workflow now'
  else if (overtaken) status = 'Applied; the canvas has changed since'
  else if (!current) status = 'Not applied; a later change replaced it'
  return (
    <section className="proposal" aria-label="Proposed change">
      <h3 className="small">
        Proposed change <span className="muted">· {status}</span>
      </h3>
      {draft.note && <p className="small">{draft.note}</p>}
      {!onCanvas && <Summary change={change} />}
      {skills.length > 0 && (
        <p className="warning small">
          <strong>Save {skills.length === 1 ? 'its skill' : 'its skills'} first:</strong>{' '}
          {skills.map((skill, index) => (
            <span key={skill.id}>
              {index > 0 && ', '}
              <a href={draftHref(skill)} target="_blank" rel="noreferrer">
                {skill.slug}
              </a>
            </span>
          ))}{' '}
          (opens in a new tab). You can apply the change now, but saving the workflow is refused until then.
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
            <button type="button" onClick={() => onApply(draft)}>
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
          <details>
            <summary className="small">Line by line</summary>
            <DocumentChanges before={document as Record<string, unknown>} after={draft.document} />
          </details>
        </>
      )}
    </section>
  )
}

function Summary({ change }: { change: ProposedChange }) {
  const steps = (ids: string[]) =>
    ids.map((id, index) => (
      <span key={id}>
        {index > 0 && ', '}
        <code>{id}</code>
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
