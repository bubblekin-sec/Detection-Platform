import { useRef, type MouseEvent } from 'react'

import { followLink } from '../routes'
import { Composer, Transcript } from './AssistantConversation'
import { useAssistant } from './useAssistant'

const EXAMPLE =
  'A workflow that reads an article and lists the ATT&CK techniques it describes, using the extract-behaviours skill.'

/**
 * The library assistant (`/library/assistant`): a conversation that writes workflow and skill definitions. Each
 * message is a worker run of the seeded `assistant` workflow; what it writes arrives as drafts, which open in the
 * editor and become versions only when a person saves them there. It cannot run anything. One reply at a time.
 */
export function AssistantPage({ onNavigate, pollMs }: { onNavigate: (href: string) => void; pollMs?: number }) {
  const input = useRef<HTMLTextAreaElement>(null)
  const assistant = useAssistant({ storageKey: 'library-assistant', pollMs, onReply: () => input.current?.focus() })
  const { entries, startOver, setMessage } = assistant
  const go = (event: MouseEvent<HTMLAnchorElement>, href: string) => followLink(event, () => onNavigate(href))

  return (
    <section className="page assistant-page">
      <div className="page-header page-header-row">
        <div>
          <a className="back-link" href="/library" onClick={(event) => go(event, '/library')}>
            ← Library
          </a>
          <h1>Library assistant</h1>
          <p className="muted">
            Describe a workflow or skill, or ask it to run a saved workflow. The assistant reads the library, asks when
            a request is unclear and saves validated drafts; a run it proposes waits for you to click Start run here,
            and then shows under Runs. Nothing runs or becomes a version until you do, or until you save a draft.
          </p>
        </div>
        {entries.length > 0 && (
          <div className="library-actions">
            <button type="button" className="secondary" onClick={() => startOver()}>
              New conversation
            </button>
          </div>
        )}
      </div>

      {entries.length === 0 ? (
        <div className="assistant-empty muted">
          <p>
            It can list the tools and saved definitions, start from an existing one, check a document as saving would,
            and save drafts. A workflow can only use saved skills, so a new skill is drafted and saved first. When a
            workflow needs a tool nobody has built, it files a request for a developer instead. Asked to run a saved
            workflow (“run soc-briefing on article 23”), it proposes the run for you to start; workflows that query a
            security platform's tenant are started from their own page.
          </p>
          <p>
            For example: “{EXAMPLE}”{' '}
            <button type="button" className="link-button" onClick={() => setMessage(EXAMPLE)}>
              Use this example
            </button>
          </p>
        </div>
      ) : (
        <Transcript assistant={assistant} onNavigate={onNavigate} />
      )}

      <Composer assistant={assistant} inputRef={input} />
    </section>
  )
}
